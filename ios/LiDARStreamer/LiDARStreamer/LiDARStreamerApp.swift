import SwiftUI

@main
struct LiDARStreamerApp: App {
    @StateObject private var controller = StreamController()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            ContentView(controller: controller)
                .onOpenURL { controller.open($0) }
                .onChange(of: scenePhase) { _, phase in
                    // ARKit cannot run in the background.
                    switch phase {
                    case .background: controller.suspend()
                    case .active: controller.resume()
                    default: break
                    }
                }
        }
    }
}
