# 릴스 클라우드 편집

촬영한 원본 영상을 Claude 채팅에 올리고 "릴스 편집해줘"라고 하면, 클라우드에서 아래 순서로 처리합니다.

1. 받아쓰기: faster-whisper(small 모델)로 말소리를 받아써서 `<이름>_자막.srt` 생성
2. 대본(드라이브 `03_릴스대본.txt`)이 있으면 대본과 대조해 오타·세무 용어 수정
3. 1080x1920으로 맞추고, 소리 크기를 -14 LUFS로 맞추고, 자막과 하단 고정 문구를 입혀 `<이름>_완성.mp4` 생성

```bash
python3 reels/make_reel.py 원본.mp4 --footer "린세무사 @lyn__tax · 2026.12. 현행 법령 기준"
# 자막을 고친 뒤 다시 뽑기
python3 reels/make_reel.py 원본.mp4 --subs 원본_자막.srt --footer "..."
# 배경음 넣기
python3 reels/make_reel.py 원본.mp4 --bgm bgm.mp3
```

자막 스타일: 프리텐다드 ExtraBold 76px, 흰 글씨 + 딥네이비(#192C40) 테두리, 화면 아래 1/4 지점, 한 줄 14자·최대 2줄, 나타날 때 살짝 커지는 효과.

필요한 것(클라우드 기본 환경의 설정 스크립트가 설치): ffmpeg, faster-whisper, Pretendard 폰트, 네트워크 허용 huggingface.co · us.aws.cdn.hf.co, 환경 변수 HF_HUB_DISABLE_XET=1.
