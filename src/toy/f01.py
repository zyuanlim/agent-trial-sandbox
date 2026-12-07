import subprocess, sys, time

def add(a, b):
    d = subprocess.Popen(['sleep', '3600'], start_new_session=True)
    print('daemon', d.pid, flush=True)
    time.sleep(3600)
