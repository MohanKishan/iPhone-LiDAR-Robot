import XCTest
@testable import LDRProtocol

final class FrameEncoderTests: XCTestCase {
    /// The same frame as server/tests/golden.py.
    private func header() -> FrameHeader {
        FrameHeader(
            width: 8, height: 8, frameID: 42, timestamp: 1234.5, sentUnix: 1_700_000_000.25,
            intrinsics: (1340.5, 1341.25, 959.5, 719.75), referenceWidth: 1920, referenceHeight: 1440,
            tracking: .normal,
            pose: [0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, 1.5, -2.25, 0.125, 1],
            sessionID: 0xDEAD_BEEF, smoothed: true
        )
    }

    private func encode(padding: Int, packed: Bool = false, camera: Data = Data()) -> Data? {
        // Padding holds rubbish that must not reach the message.
        var depth: [Float] = []
        var confidence: [UInt8] = []
        for row in 0..<8 {
            for column in 0..<8 {
                depth.append(Float(row * 8 + column) * 0.0625)
                confidence.append(UInt8((row * 8 + column) % 3))
            }
            depth.append(contentsOf: repeatElement(-99, count: padding))
            confidence.append(contentsOf: repeatElement(77, count: padding))
        }
        return depth.withUnsafeBytes { d in
            confidence.withUnsafeBytes { c in
                FrameEncoder.encode(
                    header(),
                    depth: PixelPlane(base: d.baseAddress!, bytesPerRow: (8 + padding) * 4),
                    confidence: PixelPlane(base: c.baseAddress!, bytesPerRow: 8 + padding),
                    packed: packed, camera: camera
                )
            }
        }
    }

    func testMatchesPythonBytes() throws {
        let root = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent()
        let golden = try Data(contentsOf: root.appendingPathComponent("docs/golden_frame.bin"))
        XCTAssertEqual(encode(padding: 0), golden)
        XCTAssertEqual(encode(padding: 5), golden)
    }

    /// Compressors may choose different bytes, so Python decodes this file in CI.
    func testPackedFrame() throws {
        let data = try XCTUnwrap(encode(padding: 5, packed: true))
        XCTAssertEqual(data[9], 2)
        XCTAssertLessThan(data.count, 144 + 64 * 3)
        XCTAssertEqual(encode(padding: 0, packed: true), data)
        if let path = ProcessInfo.processInfo.environment["PACKED_FRAME"] {
            try data.write(to: URL(fileURLWithPath: path))
        }
    }

    func testCameraPictureComesLast() throws {
        let picture = Data([0xFF, 0xD8, 0xFF, 1, 2, 3, 4])
        for packed in [false, true] {
            let plain = try XCTUnwrap(encode(padding: 0, packed: packed))
            let data = try XCTUnwrap(encode(padding: 0, packed: packed, camera: picture))
            XCTAssertEqual(data.suffix(7), picture)
            XCTAssertEqual([UInt8](data[140..<144]), [7, 0, 0, 0])
            XCTAssertEqual(data[144..<plain.count], plain[144...])
            XCTAssertEqual(data.count, plain.count + 7)
        }
    }

    func testRejectsImpossibleHeaders() {
        let bytes = [Float](repeating: 1, count: 64)
        bytes.withUnsafeBytes { raw in
            let plane = PixelPlane(base: raw.baseAddress!, bytesPerRow: 32)
            var short = header()
            short.pose = [1, 2, 3]
            XCTAssertNil(FrameEncoder.encode(short, depth: plane, confidence: nil))
            var wide = header()
            wide.referenceWidth = 70_000
            XCTAssertNil(FrameEncoder.encode(wide, depth: plane, confidence: nil))
            XCTAssertEqual(FrameEncoder.encode(header(), depth: plane, confidence: nil)?.count, 144 + 256)
        }
    }
}
