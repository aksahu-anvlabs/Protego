# Protego

**Protego** is an automated Android crash detection and emergency medical alert system. It continuously monitors built-in smartphone sensors in the background to detect sudden crashes, verifies whether the user is safe, and automatically alerts nearby medical services with the user's live GPS location and phone number if the user cannot respond.

## Project Architecture

This repository contains two core components:

1. **Main App (User Side):**

   * Runs on the driver's/user's Android device.

   * Monitors the **gyroscope**, **accelerometer**, and **sound amplitude** sensors in the background.

   * Continues running even after the user closes the app interface (requires only a one-time launch before driving).

   * Triggers a multi-attempt safety check upon detecting a potential crash and dispatches an emergency alert if the user does not respond.

2. **Receiver (Medical / Emergency Side):**

   * Listens for incoming emergency crash alerts from the Main App.

   * Displays the user's **GPS coordinates** and **phone number** so nearby medical responders can quickly locate and assist the victim.

```
protego/
├── main_app/      # User-facing Android crash detection application
├── receiver/      # Emergency/medical alert receiver application
├── screenshots/   # Mobile app screenshots
│   ├── 1.jpg
│   ├── 2.jpg
│   ├── 3.jpg
│   └── 4.jpg
└── README.md
```

*(Note: Adjust folder names above if your local directory structure differs.)*

## Screenshots

| Screenshot 1 | Screenshot 2 | Screenshot 3 | Screenshot 4 |
| :---: | :---: | :---: | :---: |
| ![Protego Screenshot 1](screenshots/1.jpg) | ![Protego Screenshot 2](screenshots/2.jpg) | ![Protego Screenshot 3](screenshots/3.jpg) | ![Protego Screenshot 4](screenshots/4.jpg) |

## Key Features

* **Multi-Sensor Crash Detection:** Combines gyroscope, accelerometer, and sound amplitude data to accurately detect sudden impacts.

* **Persistent Background Monitoring:** Open the app once before heading out; you can close the app afterward and Protego will continue running in the background.

* **False-Alarm Prevention:** Prompts the user across multiple attempts to confirm if they are okay. If the user responds, the alert is canceled.

* **Automated Emergency Dispatch:** If the user fails to respond, Protego automatically sends the user's GPS location and contact number to the Receiver / nearby medical services.

## Prerequisites

* **nvpy** Android app installed on your Android device (used to run the source code and build APKs directly on Android).

* Android device with gyroscope, accelerometer, microphone, and GPS sensors.

* Required Android permissions enabled on the target device:

  * Location / GPS (including background location)

  * Microphone (for sound amplitude monitoring)

  * Motion & Orientation Sensors (Accelerometer & Gyroscope)

  * Background Execution / Battery Optimization exemption

  * Internet / SMS (for alert transmission)

## Running & Building to APK with nvpy

This project uses the **nvpy** Android app to run the source code and build both the **Main App** and the **Receiver** into installable `.apk` files directly on your phone.

### 1. Download the Source Code

Download or copy the `main_app` and `receiver` source code folders onto your Android device's storage.

### 2. Run the Source Code in nvpy

1. Open the **nvpy** app on your Android device.

2. Load the **Main App** project folder (or the **Receiver** project folder).

3. Use the **Run** option inside **nvpy** to test the application directly on your device.

### 3. Build Android APKs

1. Open the **Main App** project in **nvpy**.

2. Tap the **Build APK** button inside **nvpy** to compile and generate the Main App `.apk` file.

3. Repeat the same steps for the **Receiver** project to generate the Receiver `.apk` file.

## How to Use

1. **Install the APKs:** Install the generated **Main App** APK on the user's Android device and the **Receiver** APK on the medical/responder device.

2. **Grant Permissions:** Open both apps and allow all requested sensor, microphone, location, and background permissions.

3. **One-Time Launch:** Before going for a drive, open the **Main App** once to start the background service. You may then close the app—Protego will continue monitoring in the background.

4. **Crash Verification & Alerting:**

   * If a sudden crash is detected, Protego will ask if you are okay over multiple attempts.

   * **If you respond:** The alert is canceled and nothing is sent.

   * **If you do not respond:** Your GPS location and phone number are automatically sent to the **Receiver** so nearby medical services can reach you quickly.