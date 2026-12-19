"""Cancellable analyzer subprocess (and its FFmpeg/OCR/download children)."""
import os
import signal
import subprocess
import threading
import time


class ScanCancelled(Exception):
    pass


class ScanProcess:
    def __init__(self):
        self.cancelled=threading.Event()
        self.lock=threading.Lock()
        self.child=None
        self.completed=False

    def cancel(self):
        with self.lock:
            if self.completed or self.cancelled.is_set():
                return False
            self.cancelled.set()
            p=self.child
        if p is not None:
            threading.Thread(target=self._stop_tree,args=(p,),daemon=True).start()
        return True

    @staticmethod
    def _stop_tree(p):
        if p.poll() is not None:
            return
        if os.name=='nt':
            # Do not kill other applications or touch their processes.
            try:
                result=subprocess.run(['taskkill','/PID',str(p.pid),'/T','/F'],
                                      stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                      creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),timeout=4)
                if result.returncode==0:
                    return
            except (OSError,subprocess.TimeoutExpired):
                pass
            if p.poll() is None:p.kill()
        else:
            try:
                os.killpg(p.pid,signal.SIGTERM)
            except ProcessLookupError:
                return
            # A grandchild may hold a handle after its parent exits.
            time.sleep(.35)
            try:
                os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError:
                pass

    def check(self):
        if self.cancelled.is_set():raise ScanCancelled()

    def commit(self, publish):
        with self.lock:
            self.check()
            result=publish()
            self.completed=True
            return result

    def run(self,cmd,log,extra_env=None):
        opts={'creationflags':getattr(subprocess,'CREATE_NO_WINDOW',0)} if os.name=='nt' else {'start_new_session':True}
        with self.lock:
            self.check()
            p=self.child=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                          encoding='utf-8',errors='replace',
                                          env={**os.environ,'PYTHONIOENCODING':'utf-8',**(extra_env or {})},**opts)
        lines=[]
        try:
            with p:
                for line in p.stdout:
                    msg=line.strip()
                    if msg and not self.cancelled.is_set():
                        lines.append(msg)
                        log(msg)
                code=p.wait()
            self.check()
            if code:
                raise ValueError('\n'.join(lines[-6:]) or 'Analyzer stopped unexpectedly.')
        finally:
            with self.lock:
                self.child=None
