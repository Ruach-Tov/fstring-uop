#!/usr/bin/env bash
# build_event_relay.sh — laptop-side: polls enclave build events, intercoms
# bocher per new event. Heath's directive 2026-12-11: "turns a silent
# failfast into a fast notification."
# Run: nohup setsid bash build_event_relay.sh > /tmp/build_relay.log 2>&1 &
set -u
CURSOR=/tmp/build_relay.cursor
EVENTS=/mnt/data/shared/build_events/events.jsonl
POLL=60

touch "$CURSOR"
while true; do
    seen=$(cat "$CURSOR" 2>/dev/null || echo 0)
    lines=$(timeout 30 ssh -T -o ConnectTimeout=15 -o BatchMode=yes enclave \
        "tail -n +$((seen + 1)) $EVENTS 2>/dev/null" 2>/dev/null)
    if [ -n "$lines" ]; then
        n=0
        while IFS= read -r line; do
            [ -z "$line" ] && continue
            n=$((n + 1))
            # only relay well-formed events (fragments/garbage skipped):
            if ! printf '%s' "$line" | grep -qE '^\{"ts":.*"status":'; then
                continue
            fi
            # intercom via local redis (dibbur's stream):
            redis-cli -h 127.0.0.1 XADD ruach:stream:bocher '*' \
                sender build-relay \
                content "#[BUILD-EVENT] $line" > /dev/null 2>&1
        done <<< "$lines"
        echo "$((seen + n))" > "$CURSOR"
        echo "$(date -u +%FT%TZ) relayed $n event(s)"
    fi
    sleep "$POLL"
done
