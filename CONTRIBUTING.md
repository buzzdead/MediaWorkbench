# Contributing

MediaWorkbench is a Linux-first Python and Qt application. Keep processing
logic independent from the GUI when possible so the terminal and desktop
interfaces can share it.

## Development setup

On Arch Linux:

```bash
sudo pacman -S python python-pyside6 imagemagick ffmpeg pngquant
python run.py
```

Run the complete unit suite before submitting a change:

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -m unittest discover -s tests -v
```

New command builders should have unit coverage. Changes involving external
encoders should also be exercised against a small real fixture and validated
with ImageMagick identify or FFprobe as appropriate.

## Project conventions

- Preserve existing user files and use conflict-safe output names.
- Keep long-running work outside the GUI thread and cancellable.
- Treat generated size estimates as estimates; report actual output sizes.
- Do not silently switch an explicitly selected hardware backend.
- Add user-visible changes to `CHANGELOG.md`.
