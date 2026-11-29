using HB_NLP_Research_Lab.Core;

namespace HelloblueGK.Tests.Unit.Core;

/// <summary>
/// Thermal analysis used to publish 3500 K, a 3500 K chamber, a 2800 K nozzle,
/// and a heat transfer rate of 5,000,000. No measurement is attached, so those
/// fields stay 0. 0 means unmeasured. A design baseline and a request
/// maxTemperature still replace temperature. CFD velocity and structural stress
/// are separate stand-ins and are not asserted here.
/// </summary>
public class ThermalTemperatureStandInTests
{
    [Fact]
    public async Task RunHighPerformanceAnalysisAsync_DoesNotPublishFixedTemperature()
    {
        var result = await new HighPerformanceThermalSolver().RunHighPerformanceAnalysisAsync();

        result.MaxTemperature.Should().Be(0);
        result.HeatTransferRate.Should().Be(0);
        result.TemperatureDistribution.Should().BeEmpty();
        result.ConvergenceIterations.Should().Be(120);
        result.Accuracy.Should().Be(HighPerformanceCFDSolver.UnprovenSolverAccuracy);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithoutBaselineOrOverride_DoesNotPublishFixedTemperature()
    {
        using var engine = new HelloblueGKEngine();

        var thermal = await engine.AnalyzeEngineAsync("Unmeasured", "Thermal");
        var multi = await engine.AnalyzeEngineAsync("Unmeasured", "MultiPhysics");

        thermal.ThermalAnalysis.MaxTemperature.Should().Be(0);
        thermal.PerformanceMetrics.Should().NotContainKey("MaxTemperature");
        multi.ThermalAnalysis.MaxTemperature.Should().Be(0);
        multi.PerformanceMetrics.Should().NotContainKey("MaxTemperature");
        multi.MultiPhysicsResult.ThermalResult.MaxTemperature.Should().Be(0);
        multi.MultiPhysicsResult.ThermalResult.HeatTransferRate.Should().Be(0);
        multi.MultiPhysicsResult.ThermalResult.TemperatureDistribution.Should().BeEmpty();
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithBaseline_StillReplacesTemperature()
    {
        using var engine = new HelloblueGKEngine();
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 2_200_000,
            specificImpulse: 350,
            chamberPressure: 300,
            efficiency: 0.95);

        var result = await engine.AnalyzeEngineAsync("Raptor", "Thermal", null, baseline);

        // 2500 + 0.95 * 1500, then scaled by clamp(300 / 250, 0.5, 1.5) = 1.2.
        result.ThermalAnalysis.MaxTemperature.Should().BeApproximately(4710, 0.0001);
        result.PerformanceMetrics["MaxTemperature"].Should().BeApproximately(4710, 0.0001);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithMaxTemperature_StillAppliesRequestOverride()
    {
        using var engine = new HelloblueGKEngine();

        var result = await engine.AnalyzeEngineAsync(
            "Override",
            "MultiPhysics",
            new Dictionary<string, object>
            {
                ["maxTemperature"] = 4100,
                ["heatTransferRate"] = 1234
            });

        result.ThermalAnalysis.MaxTemperature.Should().Be(4100);
        result.PerformanceMetrics["MaxTemperature"].Should().Be(4100);
        result.MultiPhysicsResult.ThermalResult.TemperatureDistribution["chamber"].Should().Be(4100);
        result.MultiPhysicsResult.ThermalResult.TemperatureDistribution.Should().NotContainKey("nozzle");
        result.MultiPhysicsResult.ThermalResult.HeatTransferRate.Should().Be(1234);
    }
}
