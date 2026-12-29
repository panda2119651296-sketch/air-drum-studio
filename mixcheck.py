"""从 air_drum_usb_midi 工程目录运行 python mixcheck.py。只测试离线混音，不接入扬声器或 USB。"""
from pathlib import Path
import sys, csv
from queue import SimpleQueue
from copy import deepcopy
sys.path.insert(0,str(Path('tools').resolve()))
from studio_audio import DrumAudio, load_drums, MAX_VOICES
def mixer():
    engine=DrumAudio.__new__(DrumAudio)
    engine.error=None
    engine.inbox=SimpleQueue()
    engine.voices=[]
    engine.release_frames=384
    engine.rendered_hits=engine.max_mix_wait_ms=0
    return engine
bank=load_drums(48000)
with open('mixcheck.csv','w',encoding='utf-8-sig',newline='') as out:
    writer=csv.writer(out)
    writer.writerow(['间隔ms','事件序号','音符','混音计数增量','首个5ms音频块与未加新击时不同','混音前声部数'])
    for gap in (125,75,50):
        engine=mixer()
        changed=0
        total=0
        peak=0
        for n in range(100):
            note=(38,42)[n%2]
            prev=len(engine.voices)
            control=mixer()
            control.voices=deepcopy(engine.voices)
            ref=control._mix(bank,240,1)
            before=engine.rendered_hits
            engine.play(note,80)
            block=engine._mix(bank,240,1)
            inc=engine.rendered_hits-before
            changed+=block!=ref
            total+=inc
            peak=max(peak,prev+1)
            writer.writerow([gap,n+1,note,inc,int(block!=ref),prev])
            for _ in range(gap//5-1):
                engine._mix(bank,240,1)
        print(gap,total,changed,peak,MAX_VOICES)
        assert total==changed==100 and peak<=MAX_VOICES
