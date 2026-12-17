"""Bounded local execution and an optional local Docker execution adapter."""
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import time

from production.contracts import StopRequested


class LocalExecution:
    def run(self,command,*,environment,cwd,timeout,check_control,progress,log_path,on_start):
        import lifecycle
        Path(log_path).parent.mkdir(parents=True,exist_ok=True)
        started=time.monotonic()
        proc=subprocess.Popen(command,cwd=cwd,env=environment,stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT,start_new_session=True)
        selector=selectors.DefaultSelector()
        pending=b''
        try:
            # Launch observers are optional. A failing observer must still stop
            # the owned process before propagating its exception.
            if on_start is not None:
                on_start(proc.pid,lifecycle.process_identity(proc.pid))
            selector.register(proc.stdout,selectors.EVENT_READ)
            with open(log_path,'wb') as log:
                while True:
                    check_control()
                    if time.monotonic()-started>timeout:
                        raise TimeoutError('stage execution deadline exceeded')
                    for key,_ in selector.select(timeout=0.2):
                        chunk=os.read(key.fileobj.fileno(),65536)
                        if not chunk:
                            selector.unregister(key.fileobj)
                            continue
                        log.write(chunk)
                        log.flush()
                        pending+=chunk
                        while b'\n' in pending:
                            line,pending=pending.split(b'\n',1)
                            progress(line[-8192:].decode(errors='replace'))
                        if len(pending)>8192:
                            pending=pending[-8192:]
                    if proc.poll() is not None and not selector.get_map():
                        if pending:
                            progress(pending.decode(errors='replace'))
                        return proc.returncode
        except BaseException:
            self._stop(proc)
            raise
        finally:
            selector.close()
            proc.stdout.close()

    @staticmethod
    def _stop(proc):
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid,signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid,signal.SIGKILL)
                proc.wait(timeout=10)
        except ProcessLookupError:
            pass


class DockerExecution:
    """Run a stage in an already-built local image, never launch paid instances.

    Shared roots must be explicitly mounted at the same absolute paths so the
    single local financial authority remains common to every stage/container.
    Secrets use a mode-0600 temporary env file rather than command-line values.
    """
    def __init__(self,image,mounts,cpus=4,memory='8g'):
        self.image,self.mounts,self.cpus,self.memory=image,mounts,cpus,memory

    def run(self,command,*,environment,cwd,timeout,check_control,progress,log_path,on_start):
        import tempfile
        import uuid
        name='gilded-stage-'+uuid.uuid4().hex
        fd,env_path=tempfile.mkstemp(prefix='gilded-env-',suffix='.tmp')
        try:
            with os.fdopen(fd,'w') as out:
                for key,value in environment.items():
                    if key.startswith(('GILDED_ECHO_','HF_','OLLAMA_','PIXABAY_')):
                        if '\n' in value or '\r' in value:
                            raise ValueError('multiline environment is not supported; use secret files')
                        out.write(key+'='+value+'\n')
            docker=['docker','run','--rm','--init','--name',name,'--network','bridge','--read-only',
                    '--cpus',str(self.cpus),'--memory',self.memory,'--cap-drop','ALL','--security-opt','no-new-privileges',
                    '--tmpfs','/tmp:rw,noexec,nosuid,size=1g','--env-file',env_path,'--workdir',str(cwd)]
            for root in self.mounts:
                path=str(Path(root).resolve())
                docker+=['--mount',f'type=bind,source={path},target={path}']
            # Use the container Python, not the host virtualenv interpreter.
            inner=['python' if str(command[0]).endswith(('python','python3')) else command[0],*command[1:]]
            return LocalExecution().run(docker+[self.image,*inner],environment=os.environ.copy(),cwd=cwd,
                timeout=timeout,check_control=check_control,progress=progress,log_path=log_path,on_start=on_start)
        finally:
            # Named container belongs to this invocation; no executable-wide kills.
            subprocess.run(['docker','stop','--time','10',name],capture_output=True,timeout=20,check=False)
            Path(env_path).unlink(missing_ok=True)
