# Installing the iPhone app

## Free, from Windows

Follow the steps in the [README](../README.md#3-put-the-app-on-the-iphone).

The rest of this page is the paid route through TestFlight.

# Building on the Cloud Mac

You need the Mac only to build and upload. Once the app is installed, the iPhone talks directly to the Windows laptop.

**A cloud Mac cannot see your iPhone by USB or Wi-Fi**, so the app reaches the phone through TestFlight. TestFlight needs a paid [Apple Developer Program](https://developer.apple.com/programs/) membership.

## 1. Fork the repository

Press **Fork** on GitHub, then enable workflows on the **Actions** tab of your copy.

Every push also starts `.github/workflows/ci.yml`. It compiles the app on a Mac that belongs to GitHub and checks that Swift and Python produce the same bytes. Look at this result first: it finds compile errors before you pay for Mac time.

## 2. Prepare the Cloud Mac, once

1. Connect with the method your provider gives you, usually VNC or its own remote desktop client.
2. Install Xcode 26 or later from the App Store. Apple has required this version for uploads since April 2026. Open it once and let it install the iOS platform.
3. In Terminal, run `xcode-select --install` if `git --version` does not work.
4. Clone: `git clone https://github.com/YOUR_NAME/iPhone-LiDAR-Robot.git`.

It is a rented computer: sign out of Xcode, GitHub and your Apple Account before you give it back.

## 3. Configure signing, once

1. Xcode > Settings > Accounts: add your Apple Account.
2. Create `ios/LiDARStreamer/Local.xcconfig`. Git ignores it:

   ```
   DEVELOPMENT_TEAM = ABCDE12345
   PRODUCT_BUNDLE_IDENTIFIER = com.yourname.LiDARStreamer
   ```

   The team ID is on developer.apple.com/account under Membership details.
3. At appstoreconnect.apple.com, go to Apps > + > New App, platform iOS, with the same bundle identifier. If it is not in the list, register it under Certificates, Identifiers & Profiles > Identifiers first.

## 4. Build and upload

1. Open `ios/LiDARStreamer/LiDARStreamer.xcodeproj`.
2. Choose **Any iOS Device (arm64)** as the destination. The iOS Simulator has no LiDAR.
3. Product > Archive.
4. In the Organizer: Distribute App > TestFlight Internal Only, or App Store Connect.
5. For every later upload, raise `CURRENT_PROJECT_VERSION` in `Config.xcconfig`.

## 5. Install on the iPhone

1. In App Store Connect, open the app > TestFlight, create an internal testing group and add your own Apple Account. Internal testing needs no review.
2. Install **TestFlight** from the App Store on the iPhone, sign in and install LiDAR Streamer once the build has been processed.
3. Builds expire after 90 days.

**Without TestFlight:** export the archive as an ad hoc or development `.ipa`. The iPhone's UDID must be registered in your developer account. Then install the file from Windows with Apple Devices or a similar tool.

## 6. Connect to the laptop

1. Put both devices on the same Wi-Fi. Guest and campus networks often block devices from reaching each other; a phone hotspot avoids that.
2. On Windows, run `scripts\allow_iphone.ps1` once as administrator, then `scripts\start_all.ps1`.
3. In the dashboard, press **Connect iPhone** and scan the code with the iPhone's Camera app, or type the address into the app. Then tap **Start streaming**.
4. Allow Camera and Local Network when iOS asks.

The dashboard label must change from "No sensor" to **LIVE – iPhone LiDAR**.

| Problem | Check |
|---|---|
| "The laptop is not answering" | Firewall rule, same Wi-Fi, and no VPN on either device |
| No Local Network question appeared | Settings > Privacy & Security > Local Network |
| Streams, but the image lies on its side | Image rotation in the dashboard settings |
| "Not available" next to LiDAR | This iPhone model has no LiDAR sensor |

## First check with real data

The app has streamed from one iPhone, but its distances have not been compared with a tape measure. Confirm these before you trust the numbers:

1. Point the phone at a flat wall, 1.00 m and then 2.00 m away by tape measure. Compare the centre distance.
2. Hold it upright and sideways. The image must stay upright both times.
3. Put a box on the left. It must appear on the left in the depth image, the 3D view and the free-space view.
4. Cover the lens. The state must become UNKNOWN or STOP, never CLEAR.
5. Turn off Wi-Fi on the phone. The state must become UNKNOWN within a second.
