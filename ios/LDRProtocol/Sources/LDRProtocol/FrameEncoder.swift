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
    public static func encode(_ h: FrameHeader, depth: PixelPlane, confidence: PixelPlane?) -> Data? {
        guard
            h.pose.count == 16,
            let width = UInt16(exactly: h.width), let height = UInt16(exactly: h.height),
            let referenceWidth = UInt16(exactly: h.referenceWidth),
            let referenceHeight = UInt16(exactly: h.referenceHeight),
            depth.bytesPerRow >= h.width * 4, (confidence?.bytesPerRow ?? h.width) >= h.width
        else { return nil }

        let pixels = h.width * h.height
        var data = Data(capacity: headerSize + pixels * 5)
        data.append(contentsOf: Array("LDR1".utf8))
        data.appendLE(UInt16(1))
        data.appendLE(UInt16(headerSize))
        data.append(1)  // source: iPhone LiDAR
        data.append(1)  // depth format: Float32 metres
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
        data.appendLE(UInt32(pixels * 4))
        data.appendLE(UInt32(confidence == nil ? 0 : pixels))
        data.appendLE(h.sessionID)
        data.appendLE(UInt32(0))
        assert(data.count == headerSize)

        // Every Apple platform with ARKit is little-endian, as is the protocol.
        data.appendRows(depth, rowBytes: h.width * 4, rows: h.height)
        if let confidence { data.appendRows(confidence, rowBytes: h.width, rows: h.height) }
        return data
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
