using HB_NLP_Research_Lab;

namespace HelloblueGK.Tests.Unit.Core;

/// <summary>
/// The analysis console used to print every performance metric with a percent
/// format. Overall and ConvergenceRate are ratios. Iterations is a count.
/// ChamberPressure is bar, MaxTemperature is kelvin, and MaxStress is pascals.
/// The formatter changes the printed line only. Stored values stay in the
/// dictionary units.
/// </summary>
public class PerformanceMetricFormatTests
{
    [Theory]
    [InlineData("Overall")]
    [InlineData("ConvergenceRate")]
    public void RatioMetrics_PrintAsPercentages(string key)
    {
        const double ratio = 0.5;

        PerformanceMetricFormat.Format(key, ratio)
            .Should().Be(ratio.ToString("P"));
    }

    [Fact]
    public void Iterations_PrintAsACount()
    {
        var printed = PerformanceMetricFormat.Format("Iterations", 150);

        printed.Should().Be(150d.ToString("N0"));
        printed.Should().NotContain("%");
        printed.Should().NotBe(150d.ToString("P"));
    }

    [Fact]
    public void ChamberPressure_PrintsBar()
    {
        var printed = PerformanceMetricFormat.Format("ChamberPressure", 275.5);

        printed.Should().Be($"{275.5:0.###} bar");
        printed.Should().NotContain("%");
        PerformanceMetricFormat.Format("ChamberPressure", 300)
            .Should().Be($"{300d:0.###} bar");
    }

    [Fact]
    public void MaxTemperature_PrintsKelvin()
    {
        var printed = PerformanceMetricFormat.Format("MaxTemperature", 4100);

        printed.Should().Be($"{4100d:N0} K");
        printed.Should().NotContain("%");
        printed.Should().NotBe(4100d.ToString("P"));
    }

    [Fact]
    public void MaxStress_PrintsMegapascalsFromStoredPascals()
    {
        const double pascals = 650e6;

        var printed = PerformanceMetricFormat.Format("MaxStress", pascals);

        printed.Should().Be($"{pascals / 1e6:F1} MPa");
        printed.Should().NotContain("%");
        printed.Should().NotBe(pascals.ToString("P"));
    }

    [Fact]
    public void MeshQuality_IsNotAssumedToBeARatio()
    {
        var printed = PerformanceMetricFormat.Format("MeshQuality", 0.99);

        printed.Should().Be(0.99.ToString("G"));
        printed.Should().NotContain("%");
    }

    [Theory]
    [InlineData("Iterations")]
    [InlineData("ChamberPressure")]
    [InlineData("MaxTemperature")]
    [InlineData("MaxStress")]
    public void NonFiniteValues_DoNotGainAUnit(string key)
    {
        PerformanceMetricFormat.Format(key, double.NaN)
            .Should().Be(double.NaN.ToString("G"));
        PerformanceMetricFormat.Format(key, double.PositiveInfinity)
            .Should().Be(double.PositiveInfinity.ToString("G"));
    }
}
