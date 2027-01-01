import SwiftUI

struct ContentView: View {
    @ObservedObject var controller: StreamController

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    LabeledContent("LiDAR", value: controller.isSupported ? "Available" : "Not available")
                    LabeledContent("Laptop") {
                        Label(connectionText, systemImage: "circle.fill")
                            .labelStyle(StatusLabelStyle(colour: connectionColour))
                    }
                    if case .retrying(let reason) = controller.connection {
                        Text("\(reason) Check that the server is running, that both devices use the same Wi-Fi, and that Local Network is on for this app in Settings > Privacy & Security.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                    if !controller.problem.isEmpty {
                        Text(controller.problem).foregroundStyle(.red)
                    }
                    if !controller.notice.isEmpty {
                        Text(controller.notice)
                    }
                    if controller.isHot {
                        Text("The iPhone is hot and may slow down. Lower the frame rate.")
                            .foregroundStyle(.orange)
                    }
                }

                Section {
                    TextField("192.168.1.20:8000", text: $controller.address)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .accessibilityLabel("Laptop address")
                    SecureField("Access token, if the server has one", text: $controller.token)
                    VStack(alignment: .leading) {
                        Text("Up to \(Int(controller.framesPerSecond)) frames per second")
                        Slider(value: $controller.framesPerSecond, in: 1...30, step: 1)
                            .accessibilityLabel("Frames per second")
                    }
                    Toggle("Steady picture, less detail", isOn: $controller.steadyDepth)
                    Toggle("Send camera picture", isOn: $controller.sendCamera)
                } header: {
                    Text("Connection")
                } footer: {
                    Text("To fill in the address, press Connect iPhone in the laptop's dashboard and scan the code with the Camera app.")
                }
                .disabled(controller.isStreaming)

                Section {
                    Button(controller.isStreaming ? "Stop streaming" : "Start streaming") {
                        if controller.isStreaming {
                            controller.stop()
                        } else {
                            Task { await controller.start() }
                        }
                    }
                    .font(.headline)
                    .frame(maxWidth: .infinity)
                    .disabled(!controller.isSupported)
                } footer: {
                    if !controller.isSupported {
                        Text("This device does not offer LiDAR scene depth.")
                    }
                }

                Section("Stream") {
                    LabeledContent("Sent", value: String(format: "%.1f FPS", controller.sentPerSecond))
                    LabeledContent("Data rate", value: String(format: "%.1f Mbit/s", controller.megabitsPerSecond))
                    LabeledContent("Depth map", value: controller.resolution)
                    LabeledContent("Reply time", value: controller.stats.roundTripMS.map { String(format: "%.0f ms", $0) } ?? "–")
                    LabeledContent("Skipped to stay live", value: "\(controller.stats.dropped)")
                    LabeledContent("Rejected by server", value: "\(controller.stats.rejected)")
                }
                .monospacedDigit()
            }
            .navigationTitle("LiDAR Streamer")
        }
    }

    private var connectionText: String {
        switch controller.connection {
        case .idle: "Not connected"
        case .connecting: "Connecting"
        case .connected: "Connected"
        case .retrying: "Reconnecting"
        case .stopped: "Stopped"
        }
    }

    private var connectionColour: Color {
        switch controller.connection {
        case .connected: .green
        case .connecting, .retrying: .orange
        case .stopped: .red
        case .idle: .gray
        }
    }
}

private struct StatusLabelStyle: LabelStyle {
    let colour: Color

    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 6) {
            configuration.icon.font(.caption2).foregroundStyle(colour)
            configuration.title
        }
    }
}
