# Isolated LaTeX compile sidecar (issue #109). pdflatex processes
# untrusted input, so it gets its own image/container: no secrets, no
# egress (internal network only), read-only rootfs, non-root, capped
# cpu/mem/pids in the composes. The pad image stays TeX-free.
FROM python:3.11.18-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34

# Package set: base + recommended + pictures (tikz/pgf) + science
# (siunitx etc.) + French babel + recommended fonts. Deliberately NOT
# texlive-full / texlive-latex-extra (multi-GB, huge CVE surface); add a
# package here deliberately when a real document needs it.
# apt-get upgrade first (issue #112): same pinned python:3.11.18-slim
# base as the pad image, same Debian security fixes pulled at build
# time (libc/openssl/zstd/passwd HIGH CVEs, no newer 3.11 digest).
# The CI image-scan job builds this image and blocks on any fixable
# HIGH/CRITICAL left, same gate as the pad image.
RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get upgrade -y && \
    apt-get install -y --no-install-recommends \
        texlive-latex-base \
        texlive-latex-recommended \
        texlive-pictures \
        texlive-science \
        texlive-lang-french \
        texlive-fonts-recommended \
        lmodern && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Stdlib-only server: remove the installer toolchain from the runtime
# image, same as the pad Dockerfile (issue #112). The base ships
# pip 24.0 / setuptools 79.0.1 / wheel 0.46.3 with fixable HIGH CVEs
# (jaraco.context vendored in setuptools, wheel); nothing at runtime
# may install packages.
RUN pip uninstall -y pip setuptools wheel

COPY server.py /app/server.py
RUN chmod 644 /app/server.py
RUN groupadd -g 10001 alcove && useradd -u 10001 -g 10001 -m -d /home/alcove alcove
ENV PYTHONUNBUFFERED=1 HOME=/tmp LATEX_PORT=8077
EXPOSE 8077
USER 10001:10001
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8077/healthz')"
CMD ["python", "/app/server.py"]
