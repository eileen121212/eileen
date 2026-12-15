import subprocess,json,re
TGT=162
def yavg(f,s,e,cx):
    out=subprocess.run(['ffmpeg','-ss',str(s),'-to',str(e),'-i',f,'-vf',f'fps=4,scale=-2:1280,crop=540:1280:{cx}:0,signalstats,metadata=print:key=lavfi.signalstats.YAVG','-f','null','-'],capture_output=True,text=True).stderr
    v=[float(x) for x in re.findall(r'YAVG=([\d.]+)',out)];return sum(v)/len(v)
U="/root/.claude/uploads/3c17523d-f489-5f5b-bb74-d06cd9096662/"
B=U+"bc043469-1000067739.mp4";A=U+"54f2d334-1000067740.mp4";M=U+"e7824a85-1000067741.mp4"
SP=1.3;PITCH=1.07
clips=[("mom",M,23.27,26.53,"head"),("lin",B,7.98,14.60,"head"),("mom",M,37.79,41.41,"head"),("lin",B,45.55,54.09,"head"),
("mom",M,45.94,48.16,"head"),("lin",B,64.11,69.6,"card"),("lin",B,82.2,91.72,"card"),("mom",M,88.48,91.46,"card"),("lin",A,23.6,31.9,"head"),("lin",A,60.1,67.6,"head")]
X={"lin":(0,133),"mom":(540,412)}
CX={B:190,A:260,M:412}
t=0;marks=[];parts=[]
for i,(who,f,s,e,band) in enumerate(clips):
    s=max(0,s-0.1);e=e+0.2;px,_=X[who];cx=CX[f];p=f"s{i:02d}.mp4";br=(TGT-yavg(f,s,e,cx))/255
    fc=(f"[0:v]setpts=(PTS-STARTPTS)/{SP},fps=30,scale=-2:1280,crop=540:1280:{cx}:0,deflicker=size=10:mode=am,eq=brightness={br:.3f}:contrast=1.05:saturation=1.1[live];"
        f"color=c=0xF6F7F9:s=1080x1920:r=30[base];[base][live]overlay={px}:640:shortest=1[a];[a][1:v]overlay=0:0:shortest=1,format=yuv420p[v];"
        f"[0:a]aresample=48000,asetrate={int(48000*PITCH)},aresample=48000,atempo={SP/PITCH:.4f}[au]")
    subprocess.run(["ffmpeg","-loglevel","error","-y","-ss",f"{s:.2f}","-to",f"{e:.2f}","-i",f,"-loop","1","-i",f"frame_{who}_{band}.png",
        "-filter_complex",fc,"-t",f"{(e-s)/SP:.3f}","-map","[v]","-map","[au]","-shortest","-ac","2","-c:v","libx264","-preset","veryfast","-crf","18","-c:a","aac","-b:a","192k",p],check=True)
    d=float(subprocess.run(["ffprobe","-v","error","-show_entries","format=duration","-of","csv=p=0",p],capture_output=True,text=True).stdout)
    marks.append((who,band,round(t,2),round(t+d,2)));t+=d;parts.append(p)
open("list.txt","w").write("".join(f"file '{p}'\n" for p in parts))
subprocess.run(["ffmpeg","-loglevel","error","-y","-f","concat","-safe","0","-i","list.txt","-c","copy","merged.mp4"],check=True)
json.dump(marks,open("marks.json","w"));print(round(t,1));[print(m) for m in marks]
