# macOS CoreMediaIO Extension Reference (`MirrorCam.plugin`)

For reference documentation (per D11, Linux is the primary implementation target):

- **Extension Type**: Modern macOS 12.3+ `CMIOExtensionProvider` System Extension (`MirrorCam.appex` inside a host app bundle), replacing deprecated DAL plugins.
- **Virtual Audio**: CoreAudio `AudioServerPlugIn` HAL driver (`/Library/Audio/Plug-Ins/HAL/`).
- **Descriptor Mutability**:
  - `kCMIOObjectPropertyName` and `kCMIODevicePropertyDeviceUID` are writable.
  - IOKit registry plane and Team ID / Bundle ID remain visible to `system_profiler SPCameraDataType`.
- **Signing & Notarization Cost (D11)**: Requires Apple Developer Program membership ($99/yr), `com.apple.developer.system-extension.install` entitlement, Developer ID signing, and Apple Notarization for Gatekeeper approval.

