FROM python:3.12-slim
WORKDIR /app
RUN mkdir /data && chown 10001:10001 /data && chmod 700 /data
COPY core.py watch.py ./
USER 10001:10001
ENTRYPOINT ["python","-B","-u","watch.py"]
CMD ["run"]
