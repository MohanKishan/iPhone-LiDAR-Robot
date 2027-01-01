import ARKit
import CoreImage
import ImageIO
import LDRProtocol

/// Runs ARKit and turns LiDAR depth into LDR1 messages. The depth map, the
/// confidence map and the intrinsics all stay in the sensor's own landscape
/// orientation; the server turns the image upright from the camera pose.
final class DepthCapture: NSObject, ARSessionDelegate, @unchecked Sendable {
    static var isSupported: Bool {
        ARWorldTrackingConfiguration.supportsFrameSemantics(.sceneDepth)
            && ARWorldTrackingConfiguration.supportsFrameSemantics(.smoothedSceneDepth)
    }

    /// The protocol sends ARConfidenceLevel raw values as 0, 1, 2. Apple's pages
    /// do not state the numbers, so confidence is only sent if they match.
    private static let confidenceIsAsExpected =
        ARConfidenceLevel.low.rawValue == 0 && ARConfidenceLevel.medium.rawValue == 1
        && ARConfidenceLevel.high.rawValue == 2

    var onProblem: ((String) -> Void)?
    var onResolution: ((String) -> Void)?

    private let client: StreamClient
    private let session = ARSession()
    private let queue = DispatchQueue(label: "lidar.capture", qos: .userInitiated)

    // Used only on `queue`.
    private var interval: TimeInterval = 0.1
    private var steady = false
    private var sendsCamera = false
    private var nextDue: TimeInterval = 0
    private var frameID: UInt64 = 0
    private var sessionID: UInt32 = 0
    private var resolution = ""
    private let images = CIContext(options: [.cacheIntermediates: false])

    init(client: StreamClient) {
        self.client = client
        super.init()
        session.delegate = self
        session.delegateQueue = queue
    }

    /// ARKit averages `smoothedSceneDepth` over several frames. That flickers less, but it
    /// loses detail and lags behind a moving phone, which blurs the room map.
    func start(framesPerSecond: Double, steady: Bool, camera: Bool) {
        queue.async { [self] in
            interval = 1 / framesPerSecond
            self.steady = steady
            sendsCamera = camera
            nextDue = 0
            frameID = 0
            resolution = ""
            sessionID = .random(in: 1 ... .max)
        }
        let configuration = ARWorldTrackingConfiguration()
        configuration.worldAlignment = .gravity
        configuration.frameSemantics = steady ? .smoothedSceneDepth : .sceneDepth
        session.run(configuration, options: [.resetTracking, .removeExistingAnchors])
    }

    func stop() { session.pause() }

    // MARK: - ARSessionDelegate, called on `queue`

    func session(_ session: ARSession, didUpdate frame: ARFrame) {
        guard let depth = steady ? frame.smoothedSceneDepth : frame.sceneDepth, frame.timestamp >= nextDue else { return }
        nextDue = max(nextDue + interval, frame.timestamp + interval / 2)
        frameID += 1  // dropped frames use up a number, so the server can count them
        guard let place = client.reserve(frameID: frameID) else { return }
        let picture = sendsCamera && place.camera ? jpeg(frame.capturedImage) : nil
        client.send(encode(frame, depth, packed: place.packed, camera: picture ?? Data()), frameID: frameID)
    }

    func session(_ session: ARSession, didFailWithError error: Error) {
        onProblem?(error.localizedDescription)
    }

    func sessionWasInterrupted(_ session: ARSession) {
        onProblem?("The camera is being used by something else.")
    }

    func sessionInterruptionEnded(_ session: ARSession) {
        onProblem?("")
    }

    private func encode(_ frame: ARFrame, _ depth: ARDepthData, packed: Bool, camera picture: Data) -> Data? {
        let depthMap = depth.depthMap
        guard CVPixelBufferGetPixelFormatType(depthMap) == kCVPixelFormatType_DepthFloat32 else {
            onProblem?("This iPhone delivers depth in a format that the app does not support.")
            return nil
        }
        let width = CVPixelBufferGetWidth(depthMap), height = CVPixelBufferGetHeight(depthMap)
        CVPixelBufferLockBaseAddress(depthMap, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(depthMap, .readOnly) }
        guard let depthPlane = plane(depthMap) else { return nil }

        var confidenceMap: CVPixelBuffer?
        if Self.confidenceIsAsExpected, let map = depth.confidenceMap,
           CVPixelBufferGetPixelFormatType(map) == kCVPixelFormatType_OneComponent8,
           CVPixelBufferGetWidth(map) == width, CVPixelBufferGetHeight(map) == height {
            confidenceMap = map
            CVPixelBufferLockBaseAddress(map, .readOnly)
        }
        defer { if let confidenceMap { CVPixelBufferUnlockBaseAddress(confidenceMap, .readOnly) } }

        let text = "\(width) × \(height)" + (confidenceMap == nil ? ", no confidence" : "")
        if text != resolution {
            resolution = text
            onResolution?(text)
        }

        let camera = frame.camera
        let k = camera.intrinsics  // pixels of capturedImage; the server scales them
        let t = camera.transform
        let tracking: FrameHeader.Tracking
        switch camera.trackingState {
        case .normal: tracking = .normal
        case .limited: tracking = .limited
        case .notAvailable: tracking = .notAvailable
        }
        let header = FrameHeader(
            width: width, height: height, frameID: frameID,
            timestamp: frame.timestamp, sentUnix: Date().timeIntervalSince1970,
            intrinsics: (k[0][0], k[1][1], k[2][0], k[2][1]),
            referenceWidth: Int(camera.imageResolution.width),
            referenceHeight: Int(camera.imageResolution.height),
            tracking: tracking,
            pose: (0..<4).flatMap { column in (0..<4).map { t[column][$0] } },
            sessionID: sessionID, smoothed: steady
        )
        return FrameEncoder.encode(
            header, depth: depthPlane, confidence: confidenceMap.flatMap(plane), packed: packed, camera: picture
        )
    }

    /// 640 pixels wide, in sensor orientation like the depth map.
    private func jpeg(_ buffer: CVPixelBuffer) -> Data? {
        let scale = 640 / CGFloat(CVPixelBufferGetWidth(buffer))
        let image = CIImage(cvPixelBuffer: buffer).transformed(by: CGAffineTransform(scaleX: scale, y: scale))
        guard let space = CGColorSpace(name: CGColorSpace.sRGB) else { return nil }
        let quality = CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String)
        return images.jpegRepresentation(of: image, colorSpace: space, options: [quality: 0.6])
    }

    private func plane(_ buffer: CVPixelBuffer) -> PixelPlane? {
        CVPixelBufferGetBaseAddress(buffer).map {
            PixelPlane(base: UnsafeRawPointer($0), bytesPerRow: CVPixelBufferGetBytesPerRow(buffer))
        }
    }
}
