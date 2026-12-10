FROM debian:trixie-slim AS desktop
RUN apt-get update && apt-get install -y --no-install-recommends \
        kodi xvfb tigervnc-scraping-server dbus-x11 xdotool x11-utils xauth libgl1-mesa-dri libglx-mesa0 \
        python3 python3-pil python3-websockets ca-certificates fonts-dejavu-core novnc websockify tigervnc-tools tini ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 runner \
    && printf '%s\n' '<!doctype html><meta charset="utf-8"><title>Tacto</title><meta http-equiv="refresh" content="0;url=/vnc.html?autoconnect=true&amp;resize=scale"><a href="/vnc.html?autoconnect=true&amp;resize=scale">Tacto öffnen</a>' >/usr/share/novnc/index.html
COPY qa/asound.conf /etc/asound.conf
ENV LIBGL_ALWAYS_SOFTWARE=1 LANG=C.UTF-8 KODI_AE_SINK=ALSA PYTHONDONTWRITEBYTECODE=1
WORKDIR /home/runner

FROM desktop AS seed
COPY LICENSE /opt/tacto/LICENSE
COPY addons/ /opt/tacto/addons/
COPY tools/package.py tools/estuary.py tools/native_skin.py tools/generate_previews.py /opt/tacto/tools/
COPY qa/acceptance.py qa/fixtures.py /opt/tacto/qa/
COPY deploy/manual/seed.py /opt/tacto/demo/seed.py
RUN python3 /opt/tacto/tools/package.py --output /packages
USER runner
RUN dbus-run-session -- xvfb-run -a -s '-screen 0 1280x720x24 -nolisten tcp +extension GLX' \
      python3 -u /opt/tacto/demo/seed.py

FROM desktop
COPY --from=seed /home/runner/seed.tar /opt/tacto/seed.tar
COPY deploy/manual/desktop.py deploy/manual/rpc.py /opt/tacto/demo/
USER runner
EXPOSE 6080
HEALTHCHECK --interval=8s --timeout=7s --start-period=120s --retries=4 \
    CMD ["python3", "/opt/tacto/demo/desktop.py", "--health"]
ENTRYPOINT ["/usr/bin/tini", "--", "python3", "-u", "/opt/tacto/demo/desktop.py"]
