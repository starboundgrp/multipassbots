import sys
import subprocess
import time
import os

start_files = [
    "./Bot3/bot.py"
]


LOG_DIR = "logs"
if not os.path.exists(LOG_DIR):
    os.makedirs(LOG_DIR)

print(f"[PebbleHost Loader] Managing {len(start_files)} bot processes.")

processes = {}
log_files = {}

def start_process(file_path):
    """Starts a bot script as a new process."""
    print(f"[PebbleHost Loader] Starting {file_path}...")
    
    log_file_name = os.path.join(LOG_DIR, os.path.normpath(file_path).replace(os.sep, '_') + ".log")
    
    log_file = open(log_file_name, 'a')
    log_files[file_path] = log_file
    
    # Redirect both stdout and stderr to capture all output
    process = subprocess.Popen([sys.executable, '-u', file_path], stdout=log_file, stderr=subprocess.STDOUT, text=True)
    processes[file_path] = process
    print(f"[PebbleHost Loader] Process started with PID {process.pid}. Logs: {log_file_name}")

for file in start_files:
    start_process(file)

while True:
    for file_path, process in processes.items():
        return_code = process.poll()
        if return_code is not None: # If poll() returns anything, the process has stopped
            print(f"[PebbleHost Loader] Process {file_path} stopped with code {return_code}. Restarting in 5 seconds...")
            if file_path in log_files and not log_files[file_path].closed:
                log_files[file_path].close()
            
            time.sleep(5)
            start_process(file_path)
    time.sleep(10) # Check processes every 10 seconds
