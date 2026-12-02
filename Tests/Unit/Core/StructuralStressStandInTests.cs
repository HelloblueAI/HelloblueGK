using System.Collections.Generic;
using System.Threading.Tasks;
using HB_NLP_Research_Lab.Core;

namespace HelloblueGK.Tests.Unit.Core;

/// <summary>
/// The high-performance structural solver used to publish 800 MPa, a 600 MPa
/// nozzle entry, and the safety factor from that stress. No structural
/// measurement is attached, so those fields stay 0. 0 means unmeasured.
/// A design baseline and a request maxStress still replace stress. Thermal
/// temperature and CFD flow are separate stand-ins and are not asserted here.
/// </summary>
public class StructuralStressStandInTests
{
    [Fact]
    public async Task RunHighPerformanceAnalysisAsync_DoesNotPublishFixedStress()
    {
        var result = await new HighPerformanceStructuralSolver().RunHighPerformanceAnalysisAsync();

        result.MaxStress.Should().Be(0);
        result.StressDistribution.Should().BeEmpty();
        result.SafetyFactor.Should().Be(0);
        result.CalculationCount.Should().Be(600_000);
        result.Accuracy.Should().Be(HighPerformanceCFDSolver.UnprovenSolverAccuracy);
        result.ConvergenceIterations.Should().Be(100);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithoutBaselineOrRequest_LeavesStressUnset()
    {
        using var engine = new HelloblueGKEngine();

        var structural = await engine.AnalyzeEngineAsync("Unmeasured", "Structural");
        var multi = await engine.AnalyzeEngineAsync("Unmeasured", "MultiPhysics");

        structural.StructuralAnalysis.MaxStress.Should().Be(0);
        structural.StructuralAnalysis.SafetyFactor.Should().Be(0);
        structural.PerformanceMetrics.Should().NotContainKey("MaxStress");
        structural.Iterations.Should().Be(100);

        multi.StructuralAnalysis.MaxStress.Should().Be(0);
        multi.StructuralAnalysis.SafetyFactor.Should().Be(0);
        multi.PerformanceMetrics.Should().NotContainKey("MaxStress");
        multi.MultiPhysicsResult.StructuralResult.MaxStress.Should().Be(0);
        multi.MultiPhysicsResult.StructuralResult.StressDistribution.Should().BeEmpty();
        multi.MultiPhysicsResult.StructuralResult.SafetyFactor.Should().Be(0);
        multi.MultiPhysicsResult.StructuralResult.CalculationCount.Should().Be(600_000);
    }

    [Fact]
    public async Task MaxStressRequest_ReplacesStressAndDoesNotLeaveNozzleStandIn()
    {
        using var engine = new HelloblueGKEngine();

        var result = await engine.AnalyzeEngineAsync(
            "Requested",
            "MultiPhysics",
            new Dictionary<string, object> { ["maxStress"] = 650e6 });

        result.StructuralAnalysis.MaxStress.Should().Be(650e6);
        result.PerformanceMetrics["MaxStress"].Should().Be(650e6);
        result.StructuralAnalysis.SafetyFactor.Should().BeApproximately(
            HighPerformanceStructuralSolver.SafetyFactorForStress(650e6),
            1e-9);
        result.MultiPhysicsResult.StructuralResult.StressDistribution["chamber"].Should().Be(650e6);
        result.MultiPhysicsResult.StructuralResult.StressDistribution.Should().NotContainKey("nozzle");
    }

    [Fact]
    public async Task DesignBaseline_StillMapsChamberPressureToStress()
    {
        using var engine = new HelloblueGKEngine();
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 2_200_000,
            specificImpulse: 330,
            chamberPressure: 300,
            efficiency: 0.9);

        var result = await engine.AnalyzeEngineAsync("Raptor", "MultiPhysics", null, baseline);

        const double expectedStress = 300 * 2.67e6;
        result.StructuralAnalysis.MaxStress.Should().BeApproximately(expectedStress, 1);
        result.PerformanceMetrics["MaxStress"].Should().BeApproximately(expectedStress, 1);
        result.StructuralAnalysis.SafetyFactor.Should().BeApproximately(
            HighPerformanceStructuralSolver.SafetyFactorForStress(expectedStress),
            1e-6);
        result.MultiPhysicsResult.StructuralResult.StressDistribution["chamber"]
            .Should().BeApproximately(expectedStress, 1);
        result.MultiPhysicsResult.StructuralResult.StressDistribution["nozzle"]
            .Should().BeApproximately(expectedStress * 0.75, 1);
    }
}
