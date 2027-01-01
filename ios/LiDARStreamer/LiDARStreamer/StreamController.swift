import AVFoundation
import SwiftUI
import UIKit

@MainActor
final class StreamController: ObservableObject {
    @AppStorage("serverAddress") var address = ""
    @AppStorage("sensorToken") var token = ""
    @AppStorage("framesPerSecond") var framesPerSecond = 30.0
    @AppStorage("steadyDepth") var steadyDepth = false
    @AppStorage("sendCamera") var sendCamera = true

    @Published private(set) var isStreaming = false
    @Published private(set) var connection: StreamClient.State = .idle
    @Published private(set) var problem = ""
    @Published private(set) var notice = ""
    @Published private(set) var resolution = "–"
    @Published private(set) var sentPerSecond = 0.0
    @Published private(set) var megabitsPerSecond = 0.0
    @Published private(set) var stats = StreamClient.Stats()
    @Published private(set) var isHot = false

    let isSupported = DepthCapture.isSupported

    private let client = StreamClient()
    private let capture: DepthCapture
    private var timer: Timer?
    private var lastSample: (time: TimeInterval, stats: StreamClient.Stats)?
    private var suspended = false

    init() {
        capture = DepthCapture(client: client)
        client.onState = { [weak self] state in
            Task { @MainActor in self?.connectionChanged(state) }
        }
        capture.onProblem = { [weak self] text in
            Task { @MainActor in self?.problem = text }
        }
        capture.onResolution = { [weak self] text in
            Task { @MainActor in self?.resolution = text }
        }
    }

    func start() async {
        guard !isStreaming, isSupported else { return }
        guard let url = StreamClient.sensorURL(from: address) else {
            problem = "Enter the address that the laptop shows, for example 192.168.1.20:8000."
            return
        }
        guard await AVCaptureDevice.requestAccess(for: .video) else {
            problem = "LiDAR needs camera access. Turn it on in Settings > Privacy & Security > Camera."
            return
        }
        guard !isStreaming else { return }
        problem = ""
        notice = ""
        resolution = "–"
        stats = StreamClient.Stats()
        lastSample = nil
        isStreaming = true
        UIApplication.shared.isIdleTimerDisabled = true
        client.start(url: url, token: token)
        capture.start(framesPerSecond: framesPerSecond, steady: steadyDepth, camera: sendCamera)
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.sample() }
        }
    }

    /// lidarstreamer://connect?address=192.168.1.20:8000, from the dashboard's QR code.
    /// Any web page can open such a link, so it never starts the stream by itself.
    func open(_ link: URL) {
        let items = URLComponents(url: link, resolvingAgainstBaseURL: false)?.queryItems
        guard link.host() == "connect",
              let new = items?.first(where: { $0.name == "address" })?.value,
              StreamClient.sensorURL(from: new) != nil
        else {
            problem = "This code does not contain a laptop address."
            return
        }
        stop()
        address = new
        problem = ""
        notice = "Address set to \(new). Tap Start streaming."
    }

    func stop() {
        suspended = false
        halt()
    }

    func suspend() {
        guard isStreaming else { return }
        suspended = true
        halt()
    }

    func resume() {
        guard suspended else { return }
        suspended = false
        Task { await start() }
    }

    private func halt() {
        capture.stop()
        client.stop()
        timer?.invalidate()
        timer = nil
        isStreaming = false
        sentPerSecond = 0
        megabitsPerSecond = 0
        UIApplication.shared.isIdleTimerDisabled = false
    }

    private func connectionChanged(_ state: StreamClient.State) {
        if case .stopped(let reason) = state {
            stop()
            problem = reason
        }
        connection = state
    }

    private func sample() {
        guard isStreaming else { return }
        let now = ProcessInfo.processInfo.systemUptime
        let current = client.snapshot()
        if let last = lastSample, now > last.time {
            sentPerSecond = Double(current.sent - last.stats.sent) / (now - last.time)
            megabitsPerSecond = Double(current.bytes - last.stats.bytes) * 8 / 1e6 / (now - last.time)
        }
        lastSample = (now, current)
        stats = current
        let heat = ProcessInfo.processInfo.thermalState
        isHot = heat == .serious || heat == .critical
    }
}
