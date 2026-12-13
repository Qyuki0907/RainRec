import json
from pathlib import Path

import win32api
import win32con
import win32event

from recorder import Session, Source


def run_worker(directory):
    with (directory / "events.jsonl").open("a", encoding="utf-8") as events:
        def notify(kind, value):
            print(json.dumps({"kind": kind, "value": str(value) if value is not None else None}),
                  file=events, flush=True)

        parent = None
        session = None
        try:
            request = json.loads((directory / "request.json").read_text(encoding="utf-8"))
            parent = win32api.OpenProcess(win32con.SYNCHRONIZE, False, request["parent"])
            if win32event.WaitForSingleObject(parent, 0) == win32event.WAIT_OBJECT_0:
                return
            source = Source(**request["source"])
            session = Session(source, request["height"], request["fps"], request["bitrate"],
                              request["duration"], Path(request["folder"]), request["replay"], notify)
            save = directory / "save"
            stop = directory / "stop"
            if stop.exists():
                return
            session.start()
            while session.thread.is_alive():
                if stop.exists() or win32event.WaitForSingleObject(parent, 80) == win32event.WAIT_OBJECT_0:
                    session.stop()
                    break
                if save.exists():
                    save.unlink()
                    session.request_replay()
        except Exception as error:
            notify("error", str(error))
        finally:
            if session is not None and session.thread.is_alive():
                session.stop()
                session.thread.join()
            if parent is not None:
                parent.Close()
