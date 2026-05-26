#!/usr/bin/env bash
# CC-Switch Codex Adapter — Stop adapters

echo "Stopping CC-Switch Codex Adapters..."

for port in 18661 18662 18663; do
    if [[ "$OSTYPE" == "msys" || "$OSTYPE" == "win32" ]]; then
        # Windows (Git Bash): netstat + taskkill
        pids=$(netstat -aon 2>/dev/null | grep ":${port} " | grep "LISTENING" | awk '{print $5}' | sort -u)
        for pid in $pids; do
            taskkill //PID "$pid" //F > /dev/null 2>&1
            echo "  Killed port $port (PID $pid)"
        done
    else
        # Linux: lsof or ss + kill
        pids=$(lsof -ti :"$port" 2>/dev/null || ss -tlnp "sport = :$port" 2>/dev/null | grep -oP 'pid=\K[0-9]+' | sort -u)
        for pid in $pids; do
            kill -9 "$pid" 2>/dev/null
            echo "  Killed port $port (PID $pid)"
        done
    fi
done

echo "Done."
