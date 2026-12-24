# a made-up 16-bit style platform level (own drawings, no game's art), 256x224
import numpy as np, math
from PIL import Image, ImageDraw
SKY=(104,176,248)
def hero(d,x,y,f,step):
    o=(24,16,32)
    d.rectangle((x+3,y,x+12,y+4),fill=(230,40,60),outline=o); d.rectangle((x+3,y+5,x+12,y+11),fill=(250,200,150),outline=o)
    d.point((x+(9 if f else 6),y+7),fill=o); d.rectangle((x+2,y+12,x+13,y+20),fill=(40,90,230),outline=o)
    a=2 if step else 0
    d.rectangle((x+2-a,y+21,x+6-a,y+26),fill=(140,80,30),outline=o); d.rectangle((x+9+a,y+21,x+13+a,y+26),fill=(140,80,30),outline=o)
def bug(d,x,y,s):
    d.ellipse((x,y,x+14,y+12),fill=(60,180,60),outline=(10,40,10)); d.rectangle((x+3,y+3,x+4,y+5),fill=(255,255,255)); d.line((x+2+s,y+13,x+4+s,y+15),fill=(240,200,40)); d.line((x+10-s,y+13,x+12-s,y+15),fill=(240,200,40))
def make():
    W=4000; im=Image.new("RGB",(W,224),SKY); d=ImageDraw.Draw(im); r=np.random.RandomState(3)
    for x in range(-40,W,170): d.ellipse((x,130,x+190,300),fill=(80,200,120),outline=(40,130,80))
    for x in range(30,W,210): d.ellipse((x,40+(x*7)%30,x+50,60+(x*7)%30),fill=(250,250,255))
    for x in range(0,W,16):
        d.rectangle((x,192,x+15,223),fill=(190,120,60),outline=(120,70,30)); d.rectangle((x,190,x+15,195),fill=(60,200,40)); d.point([(x+4,203),(x+10,212)],fill=(230,170,100))
    for x in range(200,W,240):
        for k in range(3): d.rectangle((x+16*k,120,x+16*k+15,135),fill=(240,180,40),outline=(110,60,0)); d.point((x+16*k+7,127),fill=(255,255,255))
    return im
LEVEL=make()
def frame(t):
    """(image, hero centre on screen, held mask) at 1/60 s step t"""
    run = (t//200)%4 != 3
    wx = sum(2 if ((q//200)%4!=3) else 0 for q in range(0,t)) if t<4000 else 0
    wx+=100; jt=t%150; y=164-(int(95*math.sin(jt/70*math.pi)) if jt<70 else 0)
    cam=max(0,min(4000-256,wx-112)); im=LEVEL.crop((cam,0,cam+256,224)); d=ImageDraw.Draw(im)
    for i in range(26):
        ex=300+130*i-(t//2)%200-cam
        if -16<ex<256: bug(d,ex,177,(t//8)%2)
    hero(d,wx-cam,y,1,(t//6)%2 and run)
    d.rectangle((8,8,60,15),fill=(255,255,255)); d.rectangle((200,8,240,15),fill=(255,220,0))
    return im,(wx-cam+8,y+13),(8 if run else 0)|(16 if jt<70 else 0)
