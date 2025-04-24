FROM alpine:latest
RUN apk add --update cmake cargo build-base git python3 python3-dev libidn-dev uv
# Don’t ADD local files in order to keep layers at a minimal size
RUN mkdir -p /home/poezio-user
RUN git clone https://codeberg.org/poezio/poezio.git /home/poezio-user/poezio
WORKDIR /home/poezio-user/poezio
RUN uv sync --all-extras
RUN uv add poezio_omemo git+https://codeberg.org/poezio/poezio-omemo

FROM alpine:latest
RUN apk add --update python3 ncurses-terminfo ncurses-libs
RUN adduser -D poezio-user
COPY --from=0 /home/poezio-user/poezio /home/poezio-user/poezio
RUN chown -R poezio-user:poezio-user /home/poezio-user
USER poezio-user
WORKDIR /home/poezio-user/
ENV TERM=xterm-256color
RUN mkdir -p /home/poezio-user/.local/share/poezio /home/poezio-user/.config/poezio /home/poezio-user/.cache/poezio
ENTRYPOINT ["/home/poezio-user/poezio/.venv/bin/poezio"]
