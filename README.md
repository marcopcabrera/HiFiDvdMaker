# HiFi DVD Maker

**HiFi DVD Maker** is a modern GTK4 / Libadwaita desktop application designed for Linux to easily author and create high-fidelity audio DVDs with custom cover art for your music compilation, ready to burn to physical media or play directly.

<p align="center">
  <img src="data/screenshots/main.png" alt="HiFi DVD Maker Screenshot" width="700"/>
</p>

---

## Installation

### Install from Flathub (Recommended)

The easiest way to install **HiFi DVD Maker** on any Linux distribution:

<a href='https://flathub.org/apps/io.github.marcopcabrera.HiFiDvdMaker'>
  <img width='240' alt='Download on Flathub' src='https://dl.flathub.org/assets/badges/flathub-badge-en.png'/>
</a>

Alternatively, install it via the terminal:

```bash
flatpak install flathub io.github.marcopcabrera.HiFiDvdMaker
```

To run the application:

```bash
flatpak run io.github.marcopcabrera.HiFiDvdMaker
```

## Features

- **High-Fidelity Audio Support**: Author uncompressed, CD-quality (LPCM) audio DVDs with pristine fidelity.
- **AC3 Compression Option**: Optional standard AC3 audio encoding support for maximum compatibility and space savings.
- **Multiple Output Formats**: Export your creation as an ISO disc image file or directly as a `VIDEO_TS` folder structure.
- **Standalone DVD Navigation**: Generates standard DVD tracks/chapters that allow skipping forward and backward on any home DVD player or car system using the remote control.
- **Compilation Cover Art**: Easily upload custom cover art to display as the background for your music compilation disc.
- **Multilingual Support**: Available in 13 languages.
- **GNOME Native**: Crafted with GTK4 and Libadwaita following the latest GNOME Human Interface Guidelines (HIG).
- **Secure Sandbox**: Fully sandboxed and distributed via Flathub using native portals for seamless, secure integration across Linux distributions.

## Building from Source

### Prerequisites
Make sure you have `flatpak` and `flatpak-builder` installed on your system.

### Local Build & Test
To build and install the application locally:

```bash
# Clone the repository
git clone https://github.com/marcopcabrera/HiFiDvdMaker.git
cd HiFiDvdMaker

# Build and install the Flatpak package locally
flatpak-builder --user --install --force-clean build-dir io.github.marcopcabrera.HiFiDvdMaker.json
```

```bash
# Run the installed application
flatpak run io.github.marcopcabrera.HiFiDvdMaker
```

## License

This project is licensed under the GPL-3.0-or-later License.
