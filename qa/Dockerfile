FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      kodi xvfb dbus-x11 xdotool x11-utils xauth libgl1-mesa-dri libglx-mesa0 \
      ffmpeg scrot python3 python3-pil tesseract-ocr tesseract-ocr-eng fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 runner
COPY asound.conf /etc/asound.conf
COPY . /opt/tacto-qa/
USER runner
WORKDIR /home/runner
ENV LIBGL_ALWAYS_SOFTWARE=1 LANG=C.UTF-8 KODI_AE_SINK=ALSA
ENTRYPOINT ["dbus-run-session", "--", "xvfb-run", "-a", "-s", "-screen 0 1280x720x24 -ac -nolisten tcp +extension GLX", "python3", "-u", "/opt/tacto-qa/acceptance.py"]
