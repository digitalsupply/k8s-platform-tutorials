# Optional custom image. The manifests in ../manifests use the stock
# python:3.12-alpine image plus a ConfigMap, so building this is NOT required
# to reproduce the lab.
FROM python:3.12-alpine
WORKDIR /app
COPY app.py loadgen.py /app/
EXPOSE 8080
CMD ["python", "/app/app.py"]
