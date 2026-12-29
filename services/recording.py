"""Bounded local video worker. Unannotated resized video is labelled as a derivative."""
from collections import deque
from datetime import datetime
from queue import Queue, Empty, Full
from threading import Thread, Event
import uuid
import cv2
import numpy as np

from services.evidence_service import _safe, _component


class RecordingWorker:
    def __init__(self,db,settings,cameras=None):
        self.db,self.settings=db,settings
        self.queue=Queue(settings['queue_frames'])
        self.stopping=Event()
        self.errors=Queue(32)
        self.buffers={}
        self.bytes=0
        self.writers={}
        self.dropped=0
        self.last={}
        self.rates={k:v.get('recording_fps',settings['fps']) for k,v in (cameras or {}).items()}
        self.deadline=None
        self.reference=None
        self.thread=Thread(target=self.run,name='recording',daemon=True)
        self.thread.start()

    def submit(self,camera,at,frame,active,reference=None):
        if not self.settings['enabled']:return
        if camera in self.last and (at-self.last[camera]).total_seconds()<1/self.rates.get(camera,self.settings['fps']):return
        self.last[camera]=at
        height,width=frame.shape[:2]
        target=min(width,self.settings['width'])
        image=cv2.resize(frame,(target,max(2,int(height*target/width)//2*2)))
        try:self.queue.put_nowait((camera,at,image,active,reference))
        except Full:self.dropped+=1

    def close_files(self):
        for camera,(writer,token,_) in self.writers.items():
            writer.release()
            with self.db.connect() as conn:
                conn.execute("UPDATE recordings SET status='COMPLETE',end=?,dropped=? WHERE id=?",
                    (self.last.get(camera,datetime.now().astimezone()).isoformat(),self.dropped,token))
        self.writers.clear()
        self.reference=None

    def run(self):
        while not self.stopping.is_set() or not self.queue.empty():
            try:item=self.queue.get(timeout=.1)
            except Empty:continue
            try:self.process(*item)
            except Exception:
                try:self.errors.put_nowait('Recording failed; detection and the physical ledger continue.')
                except Full:pass
                for writer,token,_ in self.writers.values():
                    writer.release()
                    with self.db.connect() as conn:conn.execute("UPDATE recordings SET status='FAILED' WHERE id=?",(token,))
                self.writers.clear()
        self.close_files()

    def process(self,camera,at,image,active,reference):
        from datetime import timedelta
        if active:
            self.deadline=at+timedelta(seconds=self.settings['post_seconds'])
            if self.reference is None:self.reference=reference or 'APP-'+uuid.uuid4().hex
        recording=self.deadline is not None and at<=self.deadline
        if not recording and self.writers:self.close_files()
        if recording:
            if camera not in self.writers:
                _component(camera);_component(self.reference)
                directory=_safe(_safe(self.db.directory)/'sessions')
                directory.mkdir(exist_ok=True)
                directory=_safe(directory/self.reference);directory.mkdir(exist_ok=True)
                token=uuid.uuid4().hex
                path=_safe(directory/(camera+'-'+token+'.avi'))
                h,w=image.shape[:2]
                writer=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*'MJPG'),self.rates.get(camera,self.settings['fps']),(w,h))
                if not writer.isOpened():raise OSError('Encoder unavailable')
                self.writers[camera]=(writer,token,(w,h))
                with self.db.connect() as conn:
                    conn.execute('INSERT INTO recordings VALUES (?,?,?,?,NULL,?,?,?,0)',
                        (token,reference,camera,at.isoformat(),path.relative_to(self.db.directory).as_posix(),'RECORDING','UNANNOTATED_DERIVATIVE'))
                for stamp,encoded in self.buffers.get(camera,()):
                    if 0<=(at-stamp).total_seconds()<=self.settings['pre_seconds']:
                        prior=cv2.imdecode(np.frombuffer(encoded,np.uint8),cv2.IMREAD_COLOR)
                        if prior is not None:writer.write(cv2.resize(prior,(w,h)))
            writer,_,size=self.writers[camera]
            writer.write(cv2.resize(image,size))
            if reference:
                with self.db.connect() as conn:
                    conn.execute('UPDATE recordings SET session_id=? WHERE id=? AND session_id IS NULL',(reference,self.writers[camera][1]))
        ok,encoded=cv2.imencode('.jpg',image,[cv2.IMWRITE_JPEG_QUALITY,75])
        if ok:
            buffer=self.buffers.setdefault(camera,deque())
            data=encoded.tobytes();buffer.append((at,data));self.bytes+=len(data)
            while buffer and (at-buffer[0][0]).total_seconds()>self.settings['pre_seconds']:
                self.bytes-=len(buffer.popleft()[1])
            while self.bytes>self.settings['buffer_mib']*1048576:
                oldest=min((v[0][0],k) for k,v in self.buffers.items() if v)[1]
                self.bytes-=len(self.buffers[oldest].popleft()[1])

    def close(self):
        self.stopping.set();self.thread.join()
