@echo off
wsl -d Ubuntu -- bash -c "exec /mnt/c/Users/Alex/Desktop/turing-original/ha_start.sh > /home/alex/ha_run.log 2>&1"
