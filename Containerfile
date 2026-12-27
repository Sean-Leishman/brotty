# brotty for a server with podman or Docker but no uv. README, "In a container", says how to start it.
FROM docker.io/library/node:22-slim AS page
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/index.html web/tsconfig.json ./
COPY web/src src
RUN npm run build

# tmux only talks to a tmux of about its own age (3.5a gets nothing from 3.7c), so it's the server's version, whatever that is.
FROM docker.io/library/python:3.13-slim AS tmux
ARG TMUX
RUN apt-get update && apt-get install -y --no-install-recommends curl gcc make bison pkg-config libevent-dev libncurses-dev
RUN curl -fsSL "https://github.com/tmux/tmux/releases/download/$TMUX/tmux-$TMUX.tar.gz" | tar xz --strip-components=1 -C /opt
RUN cd /opt && ./configure && make -j4

FROM docker.io/library/python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends libevent-core-2.1-7t64 git procps openssh-client && rm -rf /var/lib/apt/lists/*
COPY --from=tmux /opt/tmux /usr/local/libexec/tmux
# The sessions belong to the server's own tmux. With none running, a tmux started here would hold them in this container, without Claude.
RUN printf '#!/bin/sh\nexec /usr/local/libexec/tmux -N "$@"\n' > /usr/local/bin/tmux && chmod +x /usr/local/bin/tmux
# A window gets the PATH of whoever opens it, so brotty runs with yours. Debian's profile would put its own in place of it.
RUN : > /etc/profile
COPY pyproject.toml README.md LICENSE /src/
COPY gateway /src/gateway
COPY bin /src/bin
COPY skills /src/skills
COPY --from=page /web/dist /src/web/dist
RUN pip install --no-cache-dir /src && rm -r /src
CMD ["brotty"]
