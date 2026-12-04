# Third-party notices | System Python 3.14 candidate

RC5p1 includes the [supplemental Pillow binary notices](notices/system314/RC5-system314-supplement.txt) at the download root and inside the installed `maintenance.zip`. Keep them with the original Pillow LICENSE.

The [FGS license](LICENSE.md) covers eligible project material only. Keep upstream texts with the distributed components. The standalone CPython 3.12, pip and Tcl/Tk packages belong to an earlier internal candidate. They are not inputs to this dependency selection.

| Component | What the candidate distributes |
|---|---|
| Pillow 13.0.0 | Intact regular cp314 AArch64 wheel contents, including the full `pillow-13.0.0.dist-info/licenses/LICENSE` and bundled library notices. |
| pyopenvr 2.12.1401 | Python binding; BSD-3-Clause, Christopher Bruns. `licenses/openvr-LICENSE`. SteamVR supplies the ARM loader. |
| frame-voice 0.4.2 | Three reader modules; fuelCell MIT `licenses/frame-voice-LICENSE` and complete Frametop/DeeJanuz MIT `licenses/frame-voice-THIRD_PARTY_NOTICES.md`. |
| Native components | Two OpenXR layers, OpenVR adapter and streaming driver. Retain Khronos header credits and Apache-2.0 text, Valve BSD text and NDK r25c notices. See `notices/native/SOURCES.txt` for input revisions. |

Exact copies are under `notices/system314/` and `notices/native/` in the source package. No system interpreter, Valve runtime, font files or SDK distribution is included in the source archive. Paths referring to those components in the installer must remain links to the host.
