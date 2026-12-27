FROM python:3.12-slim
WORKDIR /app
RUN mkdir /data && touch /data/.init && chown -R 10001:10001 /data && chmod 700 /data
COPY stockping.py labels.py core.py watch.py console.py panel.html ./
COPY config/sites.json ./config/sites.json
USER 10001:10001
EXPOSE 8179
ENTRYPOINT ["python","-B","-u","console.py"]
