using System.Numerics;
using HB_NLP_Research_Lab.Core;

namespace HelloblueGK.Tests.Unit.Core;

/// <summary>
/// High-performance CFD used to publish flow velocity (1000, 0, 0), chamber
/// pressure 300e6, nozzle pressure 100e6, and turbulence intensity 0.05.
/// Nothing was measured. Those fields stay 0. 0 means unmeasured.
/// DeriveThrust used to publish that velocity, or otherwise CalculationCount,
/// as newtons. An unmeasured field is not thrust. A design baseline and a
/// request thrust or chamber pressure still replace the fields they own.
/// </summary>
public class CfdFlowStandInTests
{
    [Fact]
    public async Task RunHighPerformanceAnalysisAsync_DoesNotPublishFixedFlowField()
    {
        var result = await new HighPerformanceCFDSolver().RunHighPerformanceAnalysisAsync();

        result.FlowVelocity.Should().Be(Vector3.Zero);
        result.MaxVelocity.Should().Be(0);
        result.PressureDistribution.Should().BeEmpty();
        result.MaxPressure.Should().Be(0);
        result.TurbulenceIntensity.Should().Be(0);
        result.CalculationCount.Should().Be(1_000_000);
        result.Accuracy.Should().Be(HighPerformanceCFDSolver.UnprovenSolverAccuracy);
        result.ConvergenceIterations.Should().Be(150);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_DoesNotPublishVelocityOrCalculationCountAsThrust()
    {
        using var engine = new HelloblueGKEngine();

        var multi = await engine.AnalyzeEngineAsync("TestEngine", "MultiPhysics");
        var cfd = await engine.AnalyzeEngineAsync("TestEngine", "CFD");

        multi.ThrustAnalysis.MaxThrust.Should().Be(0);
        cfd.ThrustAnalysis.MaxThrust.Should().Be(0);
        multi.MultiPhysicsResult.CfdResult.FlowVelocity.Should().Be(Vector3.Zero);
        multi.MultiPhysicsResult.CfdResult.PressureDistribution.Should().BeEmpty();
        multi.MultiPhysicsResult.CfdResult.TurbulenceIntensity.Should().Be(0);
        multi.MultiPhysicsResult.CfdResult.CalculationCount.Should().Be(1_000_000);
        multi.ThrustAnalysis.MaxThrust.Should().NotBe(multi.MultiPhysicsResult.CfdResult.CalculationCount);
        multi.PerformanceMetrics.Should().NotContainKey("ChamberPressure");
        cfd.PerformanceMetrics.Should().NotContainKey("ChamberPressure");
    }

    [Fact]
    public async Task AnalyzeEngineAsync_BaselineAndRequestStillSetThrustAndPressure()
    {
        using var engine = new HelloblueGKEngine();
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 2_200_000,
            specificImpulse: 330,
            chamberPressure: 300,
            efficiency: 0.9);

        var fromBaseline = await engine.AnalyzeEngineAsync("Raptor", "MultiPhysics", null, baseline);
        var fromRequest = await engine.AnalyzeEngineAsync(
            "Requested",
            "MultiPhysics",
            new Dictionary<string, object>
            {
                ["thrust"] = 1234567d,
                ["chamberPressure"] = 275.5
            });
        var fromVelocity = await engine.AnalyzeEngineAsync(
            "Velocity",
            "CFD",
            new Dictionary<string, object> { ["maxVelocity"] = 250d });

        fromBaseline.ThrustAnalysis.MaxThrust.Should().Be(2_200_000);
        fromBaseline.PerformanceMetrics["ChamberPressure"].Should().Be(300);
        fromBaseline.MultiPhysicsResult.CfdResult.PressureDistribution["chamber"].Should().Be(300);
        fromBaseline.MultiPhysicsResult.CfdResult.PressureDistribution["nozzle"].Should().Be(100);
        fromBaseline.MultiPhysicsResult.CfdResult.FlowVelocity.X.Should().BeGreaterThan(0);
        fromBaseline.MultiPhysicsResult.CfdResult.FlowVelocity.X.Should().NotBe(1000);

        fromRequest.ThrustAnalysis.MaxThrust.Should().Be(1234567);
        fromRequest.PerformanceMetrics["ChamberPressure"].Should().Be(275.5);
        fromRequest.MultiPhysicsResult.CfdResult.PressureDistribution["chamber"].Should().Be(275.5);
        fromRequest.MultiPhysicsResult.CfdResult.PressureDistribution.Should().NotContainKey("nozzle");

        fromVelocity.ThrustAnalysis.MaxThrust.Should().Be(250_000);
        fromVelocity.ThrustAnalysis.MaxThrust.Should().NotBe(1_000_000);
    }
}
