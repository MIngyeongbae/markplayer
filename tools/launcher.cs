// MarkPlayer.exe: 같은 폴더의 .venv 로 run.py 를 실행한다. tools\build_launcher.py 가 컴파일한다.
// Windows 의 "연결 프로그램" 목록에는 .bat 이 아니라 .exe 만 올라가기 때문에 둔다.
//
// 이미 떠 있는 플레이어가 있으면 파이썬을 띄우지 않고 열 파일만 그 창으로 넘긴다.
// 넘기는 통로의 이름과 형식은 markplayer\single.py 와 같아야 한다 (한쪽을 바꾸면 다른 쪽도).
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;

[assembly: AssemblyTitle("MarkPlayer")]
[assembly: AssemblyProduct("MarkPlayer")]
[assembly: AssemblyVersion("0.2.0.0")]
[assembly: AssemblyFileVersion("0.2.0.0")]

static class Launcher
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr owner, string text, string caption, uint type);

    [DllImport("user32.dll")]
    static extern bool AllowSetForegroundWindow(int processId);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)]
    static extern bool WaitNamedPipeW(string name, uint timeout);

    [STAThread]
    static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(root, ".venv", "Scripts", "pythonw.exe");
        string script = Path.Combine(root, "run.py");

        bool newWindow = false;
        List<string> values = new List<string>();
        List<string> files = new List<string>();
        foreach (string arg in args)
        {
            // 작업 폴더를 프로그램 폴더로 옮기므로, 상대 경로로 받은 파일은 전체 경로로 바꿔 넘긴다.
            string value = arg;
            try
            {
                if (File.Exists(arg) || Directory.Exists(arg)) value = Path.GetFullPath(arg);
            }
            catch (Exception) { }
            values.Add(value);
            if (arg == "--new-window") newWindow = true;
            else if (!arg.StartsWith("--")) files.Add(value);
        }

        if (!newWindow && SendToRunning(files)) return 0;

        if (!File.Exists(python) || !File.Exists(script))
        {
            return Fail("실행에 필요한 파일이 없습니다.\n\n" + (File.Exists(python) ? script : python)
                        + "\n\nREADME.md 의 '다시 설치할 때' 를 따라 설치해 주세요.");
        }
        StringBuilder line = new StringBuilder(Quote(script));
        foreach (string value in values) line.Append(' ').Append(Quote(value));

        ProcessStartInfo info = new ProcessStartInfo(python, line.ToString());
        info.UseShellExecute = false;
        info.WorkingDirectory = root;       // 영상이 든 폴더를 붙잡고 있지 않게 한다
        try
        {
            Process.Start(info);
        }
        catch (Exception error)
        {
            return Fail("실행하지 못했습니다.\n\n" + error.Message);
        }
        return 0;
    }

    // 떠 있는 플레이어에 파일을 넘긴다. 받았다는 답("ok")이 오면 true.
    // 없거나 답이 없으면 false 를 돌려주고, 그때는 평소처럼 새로 띄운다 (그쪽에서 한 번 더 확인한다).
    static bool SendToRunning(List<string> files)
    {
        try
        {
            string name = ChannelName();
            if (!WaitNamedPipeW("\\\\.\\pipe\\" + name, 1)) return false;      // 통로가 없으면 바로 돌아온다
            using (NamedPipeClientStream pipe = new NamedPipeClientStream(".", name, PipeDirection.InOut, PipeOptions.Asynchronous))
            {
                pipe.Connect(300);
                AllowSetForegroundWindow(-1);       // 받은 쪽이 자기 창을 맨 앞으로 가져올 수 있게 한다
                byte[] message = Encoding.UTF8.GetBytes(Json(files) + "\n");
                pipe.Write(message, 0, message.Length);
                byte[] answer = new byte[2];
                int got = 0;
                while (got < 2)
                {
                    IAsyncResult read = pipe.BeginRead(answer, got, 2 - got, null, null);
                    if (!read.AsyncWaitHandle.WaitOne(2000)) return false;     // 상대가 멈춰 있다
                    int count = pipe.EndRead(read);
                    if (count <= 0) return false;
                    got += count;
                }
                return answer[0] == (byte)'o' && answer[1] == (byte)'k';
            }
        }
        catch (Exception)
        {
            return false;
        }
    }

    // single.py 의 channel_name 과 같은 값: "MarkPlayer-" + 데이터 폴더 경로의 SHA-1 앞 16자리
    static string ChannelName()
    {
        string folder = Environment.GetEnvironmentVariable("MARKPLAYER_DATA");
        if (string.IsNullOrEmpty(folder))
        {
            string local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if (string.IsNullOrEmpty(local)) local = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
            folder = Path.Combine(local, "MarkPlayer");
        }
        string text = Path.GetFullPath(folder).TrimEnd('\\', '/');
        using (SHA1 sha = SHA1.Create())
        {
            byte[] hash = sha.ComputeHash(Encoding.UTF8.GetBytes(text));
            StringBuilder hex = new StringBuilder("MarkPlayer-");
            for (int i = 0; i < 8; i++) hex.Append(hash[i].ToString("x2"));
            return hex.ToString();
        }
    }

    static string Json(List<string> files)
    {
        StringBuilder text = new StringBuilder("{\"open\":[");
        for (int i = 0; i < files.Count; i++)
        {
            if (i > 0) text.Append(',');
            text.Append('"');
            foreach (char c in files[i])
            {
                if (c == '"' || c == '\\') text.Append('\\').Append(c);
                else if (c < ' ') text.Append("\\u").Append(((int)c).ToString("x4"));
                else text.Append(c);
            }
            text.Append('"');
        }
        return text.Append("]}").ToString();
    }

    static int Fail(string text)
    {
        MessageBoxW(IntPtr.Zero, text, "MarkPlayer", 0x10);
        return 1;
    }

    // Windows 명령줄 규칙대로 인자 하나를 따옴표로 감싼다 (따옴표 앞의 역슬래시는 두 배로).
    static string Quote(string value)
    {
        StringBuilder text = new StringBuilder("\"");
        int slashes = 0;
        foreach (char c in value)
        {
            if (c == '\\')
            {
                slashes++;
                continue;
            }
            if (c == '"') text.Append('\\', slashes * 2 + 1);
            else text.Append('\\', slashes);
            text.Append(c);
            slashes = 0;
        }
        text.Append('\\', slashes * 2);
        text.Append('"');
        return text.ToString();
    }
}
