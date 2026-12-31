FROM python:3.12-slim
WORKDIR /app
RUN mkdir /data && touch /data/.init && chown -R 10001:10001 /data && chmod 700 /data
COPY stockping.py labels.py core.py watch.py console.py panel.html ./
COPY config/sites.json ./config/sites.json
USER 10001:10001
EXPOSE 8179
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python","-B","-c","import urllib.request; urllib.request.urlopen('http://127.0.0.1:8179/',timeout=3).read(1)"]
ENTRYPOINT ["python","-B","-u","console.py"]
