import Foundation

/// WebSocket link to the laptop. All state is confined to `queue`.
///
/// Only a few frames may be unacknowledged. When the network is slow,
/// new frames are dropped before they are encoded, so latency cannot build up.
final class StreamClient: @unchecked Sendable {
    enum State: Equatable {
        case idle
        case connecting
        case connected
        case retrying(reason: String)
        /// The server told this phone not to come back.
        case stopped(reason: String)
    }

    struct Stats {
        var sent = 0
        var acknowledged = 0
        var dropped = 0
        var rejected = 0
        var bytes = 0
        var roundTripMS: Double?
    }

    var onState: ((State) -> Void)?

    private static let replyTimeout: TimeInterval = 3
    private static let replacedCode = 4001
    private static let unauthorisedCode = 4002

    private let queue = DispatchQueue(label: "lidar.stream")
    private let session: URLSession
    private var request: URLRequest?
    private var task: URLSessionWebSocketTask?
    private var state: State = .idle
    private var packed = false  // whether this server understands packed frames
    private var camera = false  // and camera pictures
    private var inFlight: [UInt64: TimeInterval] = [:]
    private var connectStarted: TimeInterval = 0
    private var backoff: TimeInterval = 0.5
    private var watchdog: DispatchSourceTimer?
    private var stats = Stats()

    init() {
        let callbacks = OperationQueue()
        callbacks.maxConcurrentOperationCount = 1
        callbacks.underlyingQueue = queue
        let configuration = URLSessionConfiguration.ephemeral
        configuration.waitsForConnectivity = false
        session = URLSession(configuration: configuration, delegate: nil, delegateQueue: callbacks)
    }

    /// Accepts "192.168.1.20", "192.168.1.20:8000" or "laptop.local:8000".
    static func sensorURL(from text: String) -> URL? {
        let address = text.trimmingCharacters(in: .whitespaces)
        guard
            !address.isEmpty,
            var parts = URLComponents(string: "ws://\(address)"),
            let host = parts.host, !host.isEmpty,
            parts.path.isEmpty || parts.path == "/",
            parts.user == nil, parts.query == nil, parts.fragment == nil
        else { return nil }
        parts.port = parts.port ?? 8000
        parts.path = "/ws/sensor"
        return parts.url
    }

    func start(url: URL, token: String) {
        queue.async { [self] in
            var request = URLRequest(url: url)
            if !token.isEmpty { request.setValue(token, forHTTPHeaderField: "X-Sensor-Token") }
            self.request = request
            stats = Stats()
            backoff = 0.5
            startWatchdog()
            connect()
        }
    }

    func stop() {
        queue.async { [self] in
            request = nil
            watchdog?.cancel()
            watchdog = nil
            closeTask()
            set(.idle)
        }
    }

    struct Reservation {
        let packed: Bool
        let camera: Bool
    }

    /// Reserves a place for a frame and says how to encode it. Nil means: drop this frame.
    func reserve(frameID: UInt64) -> Reservation? {
        queue.sync {
            guard state == .connected else { return nil }
            guard inFlight.count < (packed ? 4 : 2) else {
                stats.dropped += 1
                return nil
            }
            inFlight[frameID] = Self.now
            return Reservation(packed: packed, camera: camera)
        }
    }

    /// Sends a reserved frame. Nil data gives the place back.
    func send(_ data: Data?, frameID: UInt64) {
        queue.async { [self] in
            guard let data, let task, inFlight[frameID] != nil else {
                inFlight[frameID] = nil
                return
            }
            stats.sent += 1
            stats.bytes += data.count
            task.send(.data(data)) { [weak self, weak task] error in
                if let self, let task, let error { self.fail(task, error.localizedDescription) }
            }
        }
    }

    func snapshot() -> Stats { queue.sync { stats } }

    // MARK: - On `queue`

    private static var now: TimeInterval { ProcessInfo.processInfo.systemUptime }

    private func set(_ new: State) {
        guard new != state else { return }
        state = new
        onState?(new)
    }

    private func closeTask() {
        task?.cancel(with: .normalClosure, reason: nil)
        task = nil
        inFlight.removeAll()
    }

    private func connect() {
        guard let request else { return }
        closeTask()
        set(.connecting)
        connectStarted = Self.now
        let task = session.webSocketTask(with: request)
        self.task = task
        task.resume()
        receive(on: task)
    }

    private func receive(on task: URLSessionWebSocketTask) {
        task.receive { [weak self, weak task] result in
            guard let self, let task, task === self.task else { return }
            switch result {
            case .success(let message):
                if case .string(let text) = message { self.handle(text) }
                self.receive(on: task)
            case .failure(let error):
                self.fail(task, error.localizedDescription)
            }
        }
    }

    private struct Reply: Decodable {
        let type: String
        let `protocol`: Int?
        let depth_formats: [Int]?
        let camera: Bool?
        let frame_id: UInt64?
        let result: String?
    }

    private func handle(_ text: String) {
        guard let reply = try? JSONDecoder().decode(Reply.self, from: Data(text.utf8)) else { return }
        switch reply.type {
        case "hello":
            guard reply.protocol == 1 else {
                finish("The server uses protocol \(reply.protocol ?? 0); this app uses 1.")
                return
            }
            backoff = 0.5
            packed = reply.depth_formats?.contains(2) ?? false
            camera = reply.camera ?? false
            set(.connected)
        case "ack":
            guard let id = reply.frame_id, let sentAt = inFlight.removeValue(forKey: id) else { return }
            stats.acknowledged += 1
            if reply.result != "ok" { stats.rejected += 1 }
            stats.roundTripMS = (Self.now - sentAt) * 1000
        case "error":
            stats.rejected += 1
            inFlight.removeAll()
        default:
            break
        }
    }

    private func fail(_ failed: URLSessionWebSocketTask, _ reason: String) {
        guard failed === task else { return }  // an older connection
        switch failed.closeCode.rawValue {
        case Self.replacedCode: finish("Another sensor took over.")
        case Self.unauthorisedCode: finish("The server rejected the access token.")
        default:
            closeTask()
            set(.retrying(reason: reason))
            let delay = backoff
            backoff = min(backoff * 2, 5)
            queue.asyncAfter(deadline: .now() + delay) { [weak self] in
                guard let self, self.request != nil, self.task == nil else { return }
                self.connect()
            }
        }
    }

    private func finish(_ reason: String) {
        request = nil
        watchdog?.cancel()
        watchdog = nil
        closeTask()
        set(.stopped(reason: reason))
    }

    /// Notices dead links that never report an error, such as lost Wi-Fi.
    private func startWatchdog() {
        watchdog?.cancel()
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now() + 1, repeating: 1)
        timer.setEventHandler { [weak self] in
            guard let self, let task = self.task else { return }
            let waitingSince = self.state == .connecting ? self.connectStarted : self.inFlight.values.min()
            if let waitingSince, Self.now - waitingSince > Self.replyTimeout {
                self.fail(task, "The laptop is not answering.")
            }
        }
        timer.resume()
        watchdog = timer
    }
}
