FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WAYPOINT_MAPS_DIR=/maps \
    WAYPOINT_WEB_HOST=0.0.0.0 \
    WAYPOINT_WEB_PORT=8080

WORKDIR /app
COPY pyproject.toml README.md ./
COPY qw_waypoint_gen ./qw_waypoint_gen
RUN pip install --no-cache-dir .

RUN useradd --create-home --uid 10001 waypoint \
    && mkdir -p /maps \
    && chown waypoint:waypoint /maps
USER waypoint

EXPOSE 8080
VOLUME ["/maps"]
CMD ["python", "-m", "qw_waypoint_gen.web"]
