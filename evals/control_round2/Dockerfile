FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS tools
WORKDIR /opt/cli
COPY evals/control_round2/package.json ./
RUN --network=none --mount=type=bind,source=eval-runs/local/cc-r2-prep/npm,target=/packs \
    cp /packs/package-lock.json ./ && npm ci --offline --ignore-scripts --no-fund --no-audit && npm ls --depth=0

FROM python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7 AS base
COPY eval-runs/local/cc-r2-prep/wheels/*.whl /wheels/
COPY evals/control_round2/wheels.txt /wheels/
RUN python -m pip install --no-cache-dir --no-index --find-links=/wheels --require-hashes -r /wheels/wheels.txt
ENV PATH="/opt/cli/node_modules/.bin:${PATH}" PYTHONPATH=/opt/tea PYTHONDONTWRITEBYTECODE=1 HOME=/tmp/home
WORKDIR /opt/tea
COPY agent/ agent/
COPY control/ control/
COPY runtime_bench/ runtime_bench/
USER 1000:1000
WORKDIR /tmp
CMD ["python", "/opt/probe.py"]

FROM base AS probe
COPY --from=tools /usr/local/bin/node /usr/local/bin/node
COPY --from=tools /opt/cli /opt/cli
RUN node --version
COPY eval-runs/local/cc-r2-prep/better_sqlite3.node /opt/cli/node_modules/better-sqlite3/build/Release/better_sqlite3.node
ENV NARB_DISABLE_NATIVE_CACHE=1
COPY evals/control_round2/probe.py /opt/probe.py
