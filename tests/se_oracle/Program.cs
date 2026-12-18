// Subtitle Edit as a test oracle for Subtitld's formats (tests/se_oracle/README.md).
//   gen <outdir>              every format SE writes: one reference file each, and manifest.json
//   read <file>...            for each file: the format SE detects and the cues it reads, as JSON lines
using System.Reflection;
using System.Text;
using System.Text.Json;
using Nikse.SubtitleEdit.Core.Common;
using Nikse.SubtitleEdit.Core.Interfaces;
using Nikse.SubtitleEdit.Core.SubtitleFormats;

static class Oracle
{
    static Subtitle Sample()
    {
        var s = new Subtitle();
        void Add(double a, double b, string t) => s.Paragraphs.Add(new Paragraph(t, a, b));
        Add(1000, 3520, "Hello world.");
        Add(4000, 6240, "Two lines here," + Environment.NewLine + "second line.");
        Add(10480, 12000, "<i>Italic text.</i>");
        Add(3723040, 3725520, "Past an hour.");
        s.Renumber();
        return s;
    }

    // The NTSC and drop-frame layouts are written and read at 29.97, the rest at 25.
    static double Rate(string name) =>
        System.Text.RegularExpressions.Regex.IsMatch(name, "Ntsc|DropFrame|Semicolon|ScenaristClosedCaptions|UnknownSubtitle107") ? 29.97 : 25;

    static IEnumerable<SubtitleFormat> All()
    {
        var seen = new HashSet<string>();
        foreach (var f in SubtitleFormat.AllSubtitleFormats.Concat(SubtitleFormat.GetBinaryFormats(true)).Concat(SubtitleFormat.GetTextOtherFormats()))
            if (seen.Add(f.GetType().Name)) yield return f;
    }

    static readonly HashSet<string> Binary = SubtitleFormat.GetBinaryFormats(true).Select(f => f.GetType().Name).ToHashSet();

    static string Ext(SubtitleFormat f)
    {
        var e = f.Extension;
        if (string.IsNullOrEmpty(e) || !e.StartsWith(".")) e = ".txt";
        return e.ToLowerInvariant();
    }

    static int Gen(string dir)
    {
        Configuration.Settings.General.CurrentFrameRate = 25;
        Directory.CreateDirectory(dir);
        var manifest = new List<Dictionary<string, object>>();
        foreach (var f in All())
        {
            var cls = f.GetType().Name;
            Configuration.Settings.General.CurrentFrameRate = Rate(cls);
            var path = Path.Combine(dir, cls + Ext(f));
            string how = null, error = null;
            try
            {
                var sub = Sample();
                if (!f.IsTextBased || f is IBinaryPersistableSubtitle || Binary.Contains(cls))
                {
                    if (f is IBinaryPersistableSubtitle bin)
                    {
                        using var ms = new MemoryStream();
                        var ok = bin.Save(path, ms, sub, true);
                        if (ms.Length > 0) { File.WriteAllBytes(path, ms.ToArray()); how = "binary"; }
                        else if (File.Exists(path) && new FileInfo(path).Length > 0) how = "binary";
                    }
                    if (how == null)
                    {
                        // Save(fileName, subtitle[, bool...]) as an instance or a static method
                        foreach (var m in f.GetType().GetMethods(BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static).Where(m => m.Name == "Save"))
                        {
                            var ps = m.GetParameters();
                            if (ps.Length < 2 || ps[0].ParameterType != typeof(string) || ps[1].ParameterType != typeof(Subtitle)) continue;
                            if (ps.Skip(2).Any(p => !p.HasDefaultValue && p.ParameterType != typeof(bool))) continue;
                            var values = new object[ps.Length]; values[0] = path; values[1] = Sample();
                            for (var i = 2; i < ps.Length; i++) values[i] = ps[i].HasDefaultValue ? ps[i].DefaultValue : (object)true;
                            m.Invoke(m.IsStatic ? null : f, values);
                            if (File.Exists(path) && new FileInfo(path).Length > 0) { how = "binary"; break; }
                        }
                    }
                }
                else
                {
                    var text = f.ToText(sub, "Oracle");
                    if (!string.IsNullOrEmpty(text) && !text.StartsWith("Not supported") && !text.StartsWith("Not implemented"))
                    {
                        File.WriteAllText(path, text, new UTF8Encoding(false)); how = "text";
                    }
                }
            }
            catch (Exception ex) { error = ex.GetType().Name + ": " + ex.Message; }
            if (how == null && File.Exists(path) && new FileInfo(path).Length == 0) File.Delete(path);
            manifest.Add(new() { ["class"] = cls, ["name"] = f.Name, ["extension"] = Ext(f), ["file"] = how == null ? null : Path.GetFileName(path), ["how"] = how, ["error"] = error });
        }
        File.WriteAllText(Path.Combine(dir, "manifest.json"), JsonSerializer.Serialize(manifest, new JsonSerializerOptions { WriteIndented = true }));
        Console.WriteLine($"{manifest.Count(m => m["file"] != null)} of {manifest.Count} written");
        return 0;
    }

    static object Read(string file)
    {
        Configuration.Settings.General.CurrentFrameRate = Rate(Path.GetFileNameWithoutExtension(file));
        var sub = new Subtitle();
        SubtitleFormat found = null;
        try
        {
            foreach (var f in SubtitleFormat.GetBinaryFormats(true))
            {
                if (f.IsMine(null, file)) { f.LoadSubtitle(sub, null, file); found = f; break; }
            }
            if (found == null) found = sub.LoadSubtitle(file, out _, null, true);
            if (found == null)
            {
                var lines = File.ReadAllLines(file).ToList();
                foreach (var f in SubtitleFormat.GetTextOtherFormats())
                {
                    if (f.IsMine(lines, file)) { sub = new Subtitle(); f.LoadSubtitle(sub, lines, file); found = f; break; }
                }
            }
        }
        catch (Exception ex) { return new { file = Path.GetFileName(file), error = ex.GetType().Name + ": " + ex.Message }; }
        return new
        {
            file = Path.GetFileName(file),
            @class = found?.GetType().Name,
            cues = found == null ? null : sub.Paragraphs.Select(p => new { start = p.StartTime.TotalMilliseconds / 1000.0, end = p.EndTime.TotalMilliseconds / 1000.0, text = p.Text.Replace("\r\n", "\n") }).ToList(),
        };
    }

    static int Main(string[] args)
    {
        Encoding.RegisterProvider(CodePagesEncodingProvider.Instance);
        if (args.Length >= 2 && args[0] == "gen") return Gen(args[1]);
        if (args.Length >= 2 && args[0] == "read" && args.Length > 2)
        {
            // one child process a file, so a crash in one format's reader (a stack overflow
            // cannot be caught) loses only that file
            var self = Environment.ProcessPath;
            var dll = typeof(Oracle).Assembly.Location;
            foreach (var f in args.Skip(1))
            {
                var psi = new System.Diagnostics.ProcessStartInfo(self, new[] { dll, "read", f }) { RedirectStandardOutput = true, RedirectStandardError = true };
                using var child = System.Diagnostics.Process.Start(psi);
                var output = child.StandardOutput.ReadToEnd();
                child.StandardError.ReadToEnd();
                if (!child.WaitForExit(60000)) { child.Kill(); output = ""; }
                Console.WriteLine(output.Trim().Length > 0 ? output.Trim() : JsonSerializer.Serialize(new { file = Path.GetFileName(f), error = $"crashed (exit {child.ExitCode})" }));
            }
            return 0;
        }
        if (args.Length >= 2 && args[0] == "read")
        {
            foreach (var f in args.Skip(1)) Console.WriteLine(JsonSerializer.Serialize(Read(f)));
            return 0;
        }
        Console.Error.WriteLine("usage: gen <dir> | read <file>...");
        return 2;
    }
}
