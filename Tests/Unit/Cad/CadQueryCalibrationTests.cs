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

        var directoryName = Path.GetFileName("hellobluegk-cad-" + Guid.NewGuid().ToString("N"));
        var output = Path.Join(Path.GetTempPath(), directoryName);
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
            Path.GetFileName(payload.GetProperty("step_path").GetString()).Should().Be("calibration_cube_50mm.step");
            Path.GetFileName(payload.GetProperty("stl_path").GetString()).Should().Be("calibration_cube_50mm.stl");
        }
        finally
        {
            if (Directory.Exists(output))
            {
                Directory.Delete(output, recursive: true);
            }
        }
    }

    [Fact]
    public void Calibrate_NonDefaultEdge_UsesThatEdgeInFileNamesAndMessage()
    {
        var detect = RunCad("detect");
        if (!detect.GetProperty("cadquery_available").GetBoolean())
        {
            detect.GetProperty("code").GetString().Should().Be("CADQUERY_MISSING");
            return;
        }

        var directoryName = Path.GetFileName("hellobluegk-cad-" + Guid.NewGuid().ToString("N"));
        var output = Path.Join(Path.GetTempPath(), directoryName);
        try
        {
            var payload = RunCad("calibrate", "--output", output, "--edge-mm", "25");
            payload.GetProperty("ok").GetBoolean().Should().BeTrue();
            payload.GetProperty("edge_mm").GetDouble().Should().Be(25);
            Path.GetFileName(payload.GetProperty("step_path").GetString()).Should().Be("calibration_cube_25mm.step");
            Path.GetFileName(payload.GetProperty("stl_path").GetString()).Should().Be("calibration_cube_25mm.stl");
            payload.GetProperty("message").GetString().Should().Contain("25 mm");
            payload.GetProperty("message").GetString().Should().NotContain("50 mm");
        }
        finally
        {
            if (Directory.Exists(output))
            {
                Directory.Delete(output, recursive: true);
            }
        }
    }

    [Fact]
    public void Calibrate_NonPositiveEdge_ReportsStructuredError()
    {
        var detect = RunCad("detect");
        if (!detect.GetProperty("cadquery_available").GetBoolean())
        {
            detect.GetProperty("code").GetString().Should().Be("CADQUERY_MISSING");
            return;
        }

        var directoryName = Path.GetFileName("hellobluegk-cad-" + Guid.NewGuid().ToString("N"));
        var output = Path.Join(Path.GetTempPath(), directoryName);
        try
        {
            var payload = RunCad("calibrate", "--output", output, "--edge-mm", "0");
            payload.GetProperty("ok").GetBoolean().Should().BeFalse();
            payload.GetProperty("code").GetString().Should().Be("INVALID_EDGE_LENGTH");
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

        var pythonPath = Path.Join(repoRoot, "Cad", "src");
        var existing = Environment.GetEnvironmentVariable("PYTHONPATH");
        start.Environment["PYTHONPATH"] = string.IsNullOrEmpty(existing)
            ? pythonPath
            : pythonPath + Path.PathSeparator + existing;

        using var process = Process.Start(start);
        process.Should().NotBeNull();

        // Read both redirected streams while the process runs. Reading stdout to
        // the end first can deadlock if the child fills the stderr pipe.
        var stdoutTask = process!.StandardOutput.ReadToEndAsync();
        var stderrTask = process.StandardError.ReadToEndAsync();
        var exited = process.WaitForExit(120_000);
        if (!exited)
        {
            TryKill(process);
        }

        exited.Should().BeTrue("the CAD sidecar should finish within two minutes");
        var stdout = stdoutTask.GetAwaiter().GetResult();
        var stderr = stderrTask.GetAwaiter().GetResult();
        stdout.Should().NotBeNullOrWhiteSpace(stderr);

        using var document = JsonDocument.Parse(stdout);
        return document.RootElement.Clone();
    }

    private static string FindRepoRoot()
    {
        var directory = new DirectoryInfo(AppContext.BaseDirectory);
        while (directory != null)
        {
            if (File.Exists(Path.Join(directory.FullName, "pyproject.toml")) &&
                Directory.Exists(Path.Join(directory.FullName, "Cad")))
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

        var unixVenv = Path.Join(repoRoot, ".venv", "bin", "python");
        if (File.Exists(unixVenv))
        {
            return unixVenv;
        }

        var windowsVenv = Path.Join(repoRoot, ".venv", "Scripts", "python.exe");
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
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                    UseShellExecute = false
                };
                start.ArgumentList.Add("-c");
                start.ArgumentList.Add("import sys; print(sys.executable)");
                using var process = Process.Start(start);
                if (process == null)
                {
                    continue;
                }

                var stdoutTask = process.StandardOutput.ReadToEndAsync();
                var stderrTask = process.StandardError.ReadToEndAsync();
                if (!process.WaitForExit(10_000))
                {
                    TryKill(process);
                    continue;
                }

                var output = stdoutTask.GetAwaiter().GetResult().Trim();
                _ = stderrTask.GetAwaiter().GetResult();
                if (process.ExitCode == 0 && !string.IsNullOrWhiteSpace(output))
                {
                    return output;
                }
            }
            catch (System.ComponentModel.Win32Exception)
            {
                // Try the next interpreter name.
            }
            catch (InvalidOperationException)
            {
                // Try the next interpreter name.
            }
            catch (IOException)
            {
                // Try the next interpreter name.
            }
        }

        return null;
    }

    private static void TryKill(Process process)
    {
        try
        {
            if (!process.HasExited)
            {
                process.Kill(entireProcessTree: true);
            }
        }
        catch (InvalidOperationException)
        {
            // The process exited before it could be killed.
        }
        catch (System.ComponentModel.Win32Exception)
        {
            // The process could not be killed; the timeout assertion still fails.
        }
    }
}
