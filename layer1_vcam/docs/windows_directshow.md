# Windows DirectShow / Media Foundation Reference (`MirrorCamFilter`)

For reference documentation (per D11, Linux is the primary implementation target):

- **Filter Type**: User-mode DirectShow Source Filter (`IBaseFilter`, `IAMStreamConfig`, `IKsPropertySet`) registered under `CLSID_VideoInputDeviceCategory`.
- **Virtual Audio**: Companion WASAPI loopback / Virtual Audio Cable endpoint.
- **Descriptor Mutability**:
  - `FriendlyName` in registry (`HKLM\SOFTWARE\Classes\CLSID\...`) is writable (Variant A vs Variant B).
  - PnP `DevicePath` (`ROOT\...` vs `USB\VID_...`) and kernel driver signing (EV Authenticode + WHQL for AVStream kernel drivers) are fixed by Windows PnP/Driver Signature Enforcement.
- **Signing Cost (D11)**: User-mode DirectShow DLLs load unsigned in dev/test, whereas AVStream kernel drivers require an EV code-signing certificate (~$300–$500/yr) + Microsoft Hardware Dev Center WHQL attestation.

