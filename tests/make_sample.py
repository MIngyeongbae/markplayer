"""시험용 영상과 자막을 만든다 (ffmpeg 필요).

    python tests\\make_sample.py <폴더>

sample.mp4: 20초, 1280x720. 네 구역이 각각 빨강/초록/파랑/노랑이고 오른쪽 위에 글자가 있다.
sample.smi: 한국어/영어가 함께 든 CP949 자막.
interlaced.mkv: 6초, 방송처럼 줄을 번갈아 찍은(인터레이스) 영상. 흰 막대가 옆으로 움직인다.
"""
import subprocess
import sys
from pathlib import Path

FILTER = ",".join([
    "color=c=black:s=1280x720:r=30:d=20",
    "drawbox=x=0:y=0:w=640:h=360:color=0xC03030:t=fill",
    "drawbox=x=640:y=0:w=640:h=360:color=0x30A040:t=fill",
    "drawbox=x=0:y=360:w=640:h=360:color=0x3050C0:t=fill",
    "drawbox=x=640:y=360:w=640:h=360:color=0xD0B020:t=fill",
    r"drawtext=fontfile='C\:/Windows/Fonts/malgunbd.ttf':text='%{pts\:hms}':fontsize=44:x=30:y=30:fontcolor=white",
    r"drawtext=fontfile='C\:/Windows/Fonts/malgunbd.ttf':text='경복궁 근정전':fontsize=56:x=720:y=120:fontcolor=white",
    r"drawtext=fontfile='C\:/Windows/Fonts/malgunbd.ttf':text='Gyeongbokgung Palace':fontsize=34:x=720:y=200:fontcolor=white",
    r"drawbox=x='mod(t*120\,1200)':y=660:w=80:h=40:color=white:t=fill",
])

SMI = """<SAMI>
<HEAD>
<TITLE>sample</TITLE>
<STYLE TYPE="text/css">
<!--
P { margin-left:8pt; margin-right:8pt; font-size:20pt; text-align:center; }
.KRCC { Name:한국어; lang:ko-KR; SAMIType:CC; }
.ENCC { Name:English; lang:en-US; SAMIType:CC; }
-->
</STYLE>
</HEAD>
<BODY>
<SYNC Start=1000><P Class=KRCC>첫 번째 자막<br>두 번째 줄
<SYNC Start=1000><P Class=ENCC>First subtitle<br>second line
<SYNC Start=5000><P Class=KRCC>&nbsp;
<SYNC Start=5000><P Class=ENCC>&nbsp;
<SYNC Start=6000><P Class=KRCC><font color="#ffff00">노란색</font> 자막
<SYNC Start=6000><P Class=ENCC><font color="#ffff00">Yellow</font> subtitle
<SYNC Start=12000><P Class=KRCC>&nbsp;
<SYNC Start=12000><P Class=ENCC>&nbsp;
</BODY>
</SAMI>
"""


def main() -> int:
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    video = folder / "sample.mp4"
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", FILTER,
        "-f", "lavfi", "-i", "sine=frequency=440:duration=20",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-c:a", "aac", "-shortest", str(video),
    ], check=True)
    (folder / "sample.smi").write_bytes(SMI.encode("cp949"))
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "color=c=black:s=1280x720:r=60000/1001:d=6",
        "-f", "lavfi", "-i", "color=c=white:s=120x720:r=60000/1001:d=6",
        "-filter_complex", "[0][1]overlay=x='mod(n*16,1160)':y=0,interlace=scan=tff,format=yuv420p",
        "-c:v", "libx264", "-flags", "+ilme+ildct", "-x264opts", "tff=1", "-preset", "veryfast",
        str(folder / "interlaced.mkv"),
    ], check=True)
    print(video)
    return 0


if __name__ == "__main__":
    sys.exit(main())
