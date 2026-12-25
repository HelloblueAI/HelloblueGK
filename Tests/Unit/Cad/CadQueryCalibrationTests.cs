using System.Diagnostics;
using System.Text.Json;

namespace HelloblueGK.Tests.Unit.Cad;

/// <summary>
/// Optional CadQuery calibration. These tests call the isolated Python sidecar.
/// They do not exercise engine geometry or the nozzle solver. When CadQuery is
/// absent, detection must report that absence rather than inventing a solid.
/// </summary>
public class CadQueryCalibrationTests
{
    [Fact]
    public void Detect_ReportsWhetherCadQueryIsImportable()
    {
        var payload = RunCad("detect");
        payload.GetProperty("python_executable").GetString().Should().NotBeNullOrWhiteSpace();
        payload.TryGetProperty("cadquery_available", out var available).Should().BeTrue();

        if (available.GetBoolean())
        {
            payload.GetProperty("ok").GetBoolean().Should().BeTrue();
            payload.GetProperty("code").GetString().Should().Be("CADQUERY_AVAILABLE");
        }
        else
        {
            payload.GetProperty("ok").GetBoolean().Should().BeFalse();
            payload.GetProperty("code").GetString().Should().Be("CADQUERY_MISSING");
        }
    }

    [Fact]
    public void Convert_FiftyMillimetres_IsFiveHundredthsOfAMetre()
    {
        var payload = RunCad("convert", "--kind", "length", "--value", "50", "--source", "mm", "--target", "m");
        payload.GetProperty("ok").GetBoolean().Should().BeTrue();
        payload.GetProperty("value").GetDouble().Should().Be(0.05);
    }

    [Fact]
    public void Calibrate_FiftyMillimetreCube_WhenCadQueryIsPresent()
    {
        var detect = RunCad("detect");
        if (!detect.GetProperty("cadquery_available").GetBoolean())
        {
            detect.GetProperty("code").GetString().Should().Be("CADQUERY_MISSING");
            return;
        }

        var output = Path.Combine(Path.GetTempPath(), "hellobluegk-cad-" + Guid.NewGuid().ToString("N"));
        try
        {
            var payload = RunCad("calibrate", "--output", output, "--edge-mm", "50");
            payload.GetProperty("ok").GetBoolean().Should().BeTrue();
            payload.GetProperty("code").GetString().Should().Be("CALIBRATION_PASSED");
            payload.GetProperty("edge_mm").GetDouble().Should().Be(50);
            payload.GetProperty("native").GetProperty("volume_mm3").GetDouble().Should().BeApproximately(125000, 1);
            payload.GetProperty("reimported").GetProperty("volume_mm3").GetDouble().Should().BeApproximately(125000, 1);
            File.Exists(payload.GetProperty("step_path").GetString()).Should().BeTrue();
            File.Exists(payload.GetProperty("stl_path").GetString()).Should().BeTrue();
        }
        finally
        {
            if (Directory.Exists(output))
            {
                Directory.Delete(output, recursive: true);
            }
        }
    }

    private static JsonElement RunCad(params string[] arguments)
    {
        var repoRoot = FindRepoRoot();
        var python = FindPython(repoRoot);
        python.Should().NotBeNull("a Python 3 interpreter is required to run the optional CAD sidecar");

        var start = new ProcessStartInfo
        {
            FileName = python!,
            WorkingDirectory = repoRoot,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false
        };
        start.ArgumentList.Add("-m");
        start.ArgumentList.Add("hellobluegk_cad");
        foreach (var argument in arguments)
        {
            start.ArgumentList.Add(argument);
        }

        var pythonPath = Path.Combine(repoRoot, "Cad", "src");
        var existing = Environment.GetEnvironmentVariable("PYTHONPATH");
        start.Environment["PYTHONPATH"] = string.IsNullOrEmpty(existing)
            ? pythonPath
            : pythonPath + Path.PathSeparator + existing;

        using var process = Process.Start(start);
        process.Should().NotBeNull();
        var stdout = process!.StandardOutput.ReadToEnd();
        var stderr = process.StandardError.ReadToEnd();
        process.WaitForExit(120_000).Should().BeTrue("the CAD sidecar should finish within two minutes");
        stdout.Should().NotBeNullOrWhiteSpace(stderr);

        using var document = JsonDocument.Parse(stdout);
        return document.RootElement.Clone();
    }

    private static string FindRepoRoot()
    {
        var directory = new DirectoryInfo(AppContext.BaseDirectory);
        while (directory != null)
        {
            if (File.Exists(Path.Combine(directory.FullName, "pyproject.toml")) &&
                Directory.Exists(Path.Combine(directory.FullName, "Cad")))
            {
                return directory.FullName;
            }

            directory = directory.Parent;
        }

        throw new InvalidOperationException("Could not find the repository root from the test output directory.");
    }

    private static string? FindPython(string repoRoot)
    {
        var configured = Environment.GetEnvironmentVariable("HELLOBLUEGK_CAD_PYTHON");
        if (!string.IsNullOrWhiteSpace(configured) && File.Exists(configured))
        {
            return configured;
        }

        var unixVenv = Path.Combine(repoRoot, ".venv", "bin", "python");
        if (File.Exists(unixVenv))
        {
            return unixVenv;
        }

        var windowsVenv = Path.Combine(repoRoot, ".venv", "Scripts", "python.exe");
        if (File.Exists(windowsVenv))
        {
            return windowsVenv;
        }

        foreach (var candidate in new[] { "python3", "python" })
        {
            try
            {
                var start = new ProcessStartInfo
                {
                    FileName = candidate,
                    ArgumentList = { "-c", "import sys; print(sys.executable)" },
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    UseShellExecute = false
                };
                using var process = Process.Start(start);
                if (process == null)
                {
                    continue;
                }

                var output = process.StandardOutput.ReadToEnd().Trim();
                process.WaitForExit(10_000);
                if (process.ExitCode == 0 && !string.IsNullOrWhiteSpace(output))
                {
                    return output;
                }
            }
            catch (Exception)
            {
                // Try the next interpreter name.
            }
        }

        return null;
    }
}
