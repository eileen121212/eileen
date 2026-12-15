import subprocess,os,json,sys
U="/root/.claude/uploads/3c17523d-f489-5f5b-bb74-d06cd9096662/"
B=U+"bc043469-1000067739.mp4";A=U+"54f2d334-1000067740.mp4";M=U+"e7824a85-1000067741.mp4"
SP=float(sys.argv[1]) if len(sys.argv)>1 else 1.0
clips=[("엄마",M,23.27,26.53),("린",B,7.98,14.60),("엄마",M,37.79,41.41),("린",B,45.55,54.09),
("엄마",M,45.94,48.16),("린",B,64.11,69.6),("린",B,82.2,91.72),("엄마",M,88.48,91.46),("린",A,46.44,55.48),("린",A,60.1,67.6)]
vf=f"scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,setpts=PTS/{SP},format=yuv420p"
parts=[];t=0;marks=[]
for i,(who,f,s,e) in enumerate(clips):
    s=max(0,s-0.1);e=e+0.2;p=f"c{i:02d}.mp4"
    subprocess.run(["ffmpeg","-loglevel","error","-y","-ss",f"{s:.2f}","-to",f"{e:.2f}","-i",f,"-vf",vf,"-af",f"atempo={SP},aresample=48000","-ac","2","-c:v","libx264","-preset","veryfast","-crf","18","-c:a","aac","-b:a","192k",p],check=True)
    d=(e-s)/SP;marks.append((who,round(t,2),round(t+d,2)));t+=d;parts.append(p)
open("list.txt","w").write("".join(f"file '{p}'\n" for p in parts))
subprocess.run(["ffmpeg","-loglevel","error","-y","-f","concat","-safe","0","-i","list.txt","-c","copy","합본.mp4"],check=True)
json.dump(marks,open("marks.json","w"),ensure_ascii=False);print(round(t,1),"초");print(marks)
