# Third-party notices

Alcove itself is MIT (see the root `LICENSE`). This file carries the
notices for third-party components Alcove redistributes whose own
distribution does not include a licence file, so the copyright and
permission notice travels with Alcove (self-host images, public demo,
mirrored tarballs) as their licence requires.

## Excalidraw (canvas engine, @atyrode/excalidraw fork)

Alcove's canvas is built on Excalidraw, via the `@atyrode/excalidraw`
0.18.0-15 fork (source: https://github.com/atyrode/excalidraw, branch
`pad.ws`; upstream: https://github.com/excalidraw/excalidraw). The
published tarball ships no `LICENSE` file; its `package.json` declares
MIT and the fork repository root `LICENSE` is the text below. The exact
tarball is mirrored in `vendor/excalidraw/` with the same notice next to
it; provenance and checksums are pinned in
`scripts/excalidraw-fork-mirror.json` and audited in
[EXCALIDRAW_FORK_AUDIT.md](EXCALIDRAW_FORK_AUDIT.md).

MIT License

Copyright (c) 2020 Excalidraw

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
