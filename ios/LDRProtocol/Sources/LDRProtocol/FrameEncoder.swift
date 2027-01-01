import Compression
import Foundation

/// Values of the 144-byte LDR1 header. See docs/PROTOCOL.md.
public struct FrameHeader {
    public enum Tracking: UInt8 { case notAvailable = 0, limited = 1, normal = 2 }

    public var width: Int
    public var height: Int
    public var frameID: UInt64
    public var timestamp: Double
    public var sentUnix: Double
    /// fx, fy, cx, cy at the reference resolution.
    public var intrinsics: (Float, Float, Float, Float)
    public var referenceWidth: Int
    public var referenceHeight: Int
    public var tracking: Tracking
    /// Camera-to-world, column-major, ARKit axes.
    public var pose: [Float]
    public var sessionID: UInt32
    public var smoothed: Bool

    public init(
        width: Int, height: Int, frameID: UInt64, timestamp: Double, sentUnix: Double,
        intrinsics: (Float, Float, Float, Float), referenceWidth: Int, referenceHeight: Int,
        tracking: Tracking, pose: [Float], sessionID: UInt32, smoothed: Bool
    ) {
        self.width = width
        self.height = height
        self.frameID = frameID
        self.timestamp = timestamp
        self.sentUnix = sentUnix
        self.intrinsics = intrinsics
        self.referenceWidth = referenceWidth
        self.referenceHeight = referenceHeight
        self.tracking = tracking
        self.pose = pose
        self.sessionID = sessionID
        self.smoothed = smoothed
    }
}

/// Image rows in memory. Rows may be padded, as in a CVPixelBuffer.
public struct PixelPlane {
    public let base: UnsafeRawPointer
    public let bytesPerRow: Int

    public init(base: UnsafeRawPointer, bytesPerRow: Int) {
        self.base = base
        self.bytesPerRow = bytesPerRow
    }
}

public enum FrameEncoder {
    public static let headerSize = 144

    /// One complete LDR1 message, or nil if the header values cannot be encoded.
    /// Depth is Float32 metres; confidence is UInt8 with values 0 to 2.
    /// `packed` sends half-millimetre steps, compressed, if that is smaller.
    /// `camera` is a JPEG of the same moment, in sensor orientation, or empty.
    public static func encode(
        _ h: FrameHeader, depth: PixelPlane, confidence: PixelPlane?, packed: Bool = false, camera: Data = Data()
    ) -> Data? {
        guard
            h.pose.count == 16,
            let width = UInt16(exactly: h.width), let height = UInt16(exactly: h.height),
            let referenceWidth = UInt16(exactly: h.referenceWidth),
            let referenceHeight = UInt16(exactly: h.referenceHeight),
            depth.bytesPerRow >= h.width * 4, (confidence?.bytesPerRow ?? h.width) >= h.width
        else { return nil }

        let pixels = h.width * h.height
        let payload = packed ? pack(depth, confidence, width: h.width, height: h.height) : nil
        var data = Data(capacity: headerSize + (payload?.count ?? pixels * 5) + camera.count)
        data.append(contentsOf: Array("LDR1".utf8))
        data.appendLE(UInt16(1))
        data.appendLE(UInt16(headerSize))
        data.append(1)  // source: iPhone LiDAR
        data.append(payload == nil ? 1 : 2)  // depth format: Float32 metres, or packed
        data.append(confidence == nil ? 0 : 1)
        data.append(h.smoothed ? 1 : 0)
        data.appendLE(width)
        data.appendLE(height)
        data.appendLE(h.frameID)
        data.appendLE(h.timestamp.bitPattern)
        data.appendLE(h.sentUnix.bitPattern)
        for value in [h.intrinsics.0, h.intrinsics.1, h.intrinsics.2, h.intrinsics.3] {
            data.appendLE(value.bitPattern)
        }
        data.appendLE(referenceWidth)
        data.appendLE(referenceHeight)
        data.append(h.tracking.rawValue)
        data.append(0)
        data.appendLE(UInt16(0))
        for value in h.pose { data.appendLE(value.bitPattern) }
        data.appendLE(UInt32(payload?.count ?? pixels * 4))
        data.appendLE(UInt32(confidence == nil || payload != nil ? 0 : pixels))
        data.appendLE(h.sessionID)
        data.appendLE(UInt32(camera.count))
        assert(data.count == headerSize)

        if let payload {
            data.append(payload)
            data.append(camera)
            return data
        }
        // Every Apple platform with ARKit is little-endian, as is the protocol.
        data.appendRows(depth, rowBytes: h.width * 4, rows: h.height)
        if let confidence { data.appendRows(confidence, rowBytes: h.width, rows: h.height) }
        data.append(camera)
        return data
    }

    /// Each pixel as the difference from its left neighbour, low bytes, then high
    /// bytes, then confidence, as one raw deflate stream. See docs/PROTOCOL.md.
    private static func pack(_ depth: PixelPlane, _ confidence: PixelPlane?, width: Int, height: Int) -> Data? {
        let pixels = width * height
        let rawSize = pixels * (confidence == nil ? 2 : 3)
        var raw = [UInt8](repeating: 0, count: rawSize)
        raw.withUnsafeMutableBufferPointer { out in
            for row in 0..<height {
                let source = (depth.base + row * depth.bytesPerRow).assumingMemoryBound(to: Float32.self)
                var previous: UInt16 = 0
                for column in 0..<width {
                    let scaled = source[column] * 2000 + 0.5
                    let step: UInt16 = scaled.isFinite && scaled >= 1 ? UInt16(min(scaled, 65535)) : 0
                    let delta = step &- previous
                    let zigzag = (delta << 1) ^ (0 &- (delta >> 15))
                    previous = step
                    let i = row * width + column
                    out[i] = UInt8(truncatingIfNeeded: zigzag)
                    out[pixels + i] = UInt8(truncatingIfNeeded: zigzag >> 8)
                }
                if let confidence {
                    let values = (confidence.base + row * confidence.bytesPerRow).assumingMemoryBound(to: UInt8.self)
                    for column in 0..<width { out[2 * pixels + row * width + column] = values[column] }
                }
            }
        }
        var compressed = [UInt8](repeating: 0, count: rawSize)
        // COMPRESSION_ZLIB is raw deflate, without the zlib header. 0 means: no gain.
        let size = compression_encode_buffer(&compressed, rawSize, raw, rawSize, nil, COMPRESSION_ZLIB)
        return size > 0 ? Data(compressed[0..<size]) : nil
    }
}

private extension Data {
    mutating func appendLE<T: FixedWidthInteger>(_ value: T) {
        Swift.withUnsafeBytes(of: value.littleEndian) { append(contentsOf: $0) }
    }

    mutating func appendRows(_ plane: PixelPlane, rowBytes: Int, rows: Int) {
        for row in 0..<rows {
            let start = (plane.base + row * plane.bytesPerRow).assumingMemoryBound(to: UInt8.self)
            append(start, count: rowBytes)
        }
    }
}
