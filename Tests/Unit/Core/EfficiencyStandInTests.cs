using System.Collections.Generic;
using System.Threading.Tasks;
using HB_NLP_Research_Lab.Core;

namespace HelloblueGK.Tests.Unit.Core;

/// <summary>
/// Thrust efficiency and cooling efficiency used to copy
/// <see cref="HighPerformanceCFDSolver.UnprovenSolverAccuracy"/> (50) when no
/// baseline and no request replaced them. Nothing measured that ratio, and
/// simulation results persist both fields. They stay 0. 0 means unmeasured.
/// ConvergenceRate and validation overall accuracy stay the unproven trust
/// signal. A request and a positive design baseline still replace the field
/// they own.
/// </summary>
public class EfficiencyStandInTests
{
    [Fact]
    public async Task AnalyzeEngineAsync_WithoutBaselineOrRequest_LeavesEfficiencyUnset()
    {
        using var engine = new HelloblueGKEngine();

        var cfd = await engine.AnalyzeEngineAsync("Unmeasured", "CFD");
        var thermal = await engine.AnalyzeEngineAsync("Unmeasured", "Thermal");
        var multi = await engine.AnalyzeEngineAsync("Unmeasured", "MultiPhysics");

        cfd.ThrustAnalysis.Efficiency.Should().Be(0);
        cfd.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
        cfd.PerformanceMetrics["Overall"].Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
        cfd.PerformanceMetrics["ConvergenceRate"].Should().BeApproximately(
            cfd.ConvergenceRate,
            0.0001);
        cfd.ValidationReport.OverallAccuracy.Should().Be(
            RealTimeValidationEngine.UnprovenValidationAccuracy);

        thermal.ThermalAnalysis.CoolingEfficiency.Should().Be(0);
        thermal.ThrustAnalysis.Efficiency.Should().Be(0);
        thermal.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);

        multi.ThrustAnalysis.Efficiency.Should().Be(0);
        multi.ThermalAnalysis.CoolingEfficiency.Should().Be(0);
        multi.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
        multi.MultiPhysicsResult.ThermalResult.HeatTransferEfficiency.Should().Be(0);
        multi.ValidationReport.OverallAccuracy.Should().Be(
            RealTimeValidationEngine.UnprovenValidationAccuracy);
    }

    [Fact]
    public async Task ZeroEfficiencyRequest_DoesNotFallBackToSolverAccuracy()
    {
        using var engine = new HelloblueGKEngine();

        var result = await engine.AnalyzeEngineAsync(
            "RequestedZero",
            "MultiPhysics",
            new Dictionary<string, object>
            {
                ["efficiency"] = 0.0,
                ["coolingEfficiency"] = 0.0
            });

        result.ThrustAnalysis.Efficiency.Should().Be(0);
        result.ThermalAnalysis.CoolingEfficiency.Should().Be(0);
        result.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
    }

    [Fact]
    public async Task EfficiencyRequest_StillReplacesThrustEfficiency()
    {
        using var engine = new HelloblueGKEngine();

        var result = await engine.AnalyzeEngineAsync(
            "Requested",
            "CFD",
            new Dictionary<string, object> { ["efficiency"] = 0.91 });

        result.ThrustAnalysis.Efficiency.Should().BeApproximately(0.91, 0.0001);
        result.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
    }

    [Fact]
    public async Task CoolingRequest_StillReplacesCoolingEfficiency()
    {
        using var engine = new HelloblueGKEngine();

        var byCooling = await engine.AnalyzeEngineAsync(
            "Requested",
            "Thermal",
            new Dictionary<string, object> { ["coolingEfficiency"] = 0.77 });
        var byHeatTransfer = await engine.AnalyzeEngineAsync(
            "Requested",
            "Thermal",
            new Dictionary<string, object> { ["heatTransferEfficiency"] = 0.64 });

        byCooling.ThermalAnalysis.CoolingEfficiency.Should().BeApproximately(0.77, 0.0001);
        byHeatTransfer.ThermalAnalysis.CoolingEfficiency.Should().BeApproximately(0.64, 0.0001);
        byCooling.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
    }

    [Fact]
    public async Task PositiveBaseline_StillReplacesThrustAndCoolingEfficiency()
    {
        using var engine = new HelloblueGKEngine();
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 2_200_000,
            specificImpulse: 330,
            chamberPressure: 300,
            efficiency: 0.93);

        var result = await engine.AnalyzeEngineAsync("Raptor", "MultiPhysics", null, baseline);

        result.ThrustAnalysis.Efficiency.Should().BeApproximately(0.93, 0.0001);
        result.ThermalAnalysis.CoolingEfficiency.Should().BeApproximately(0.93, 0.0001);
        result.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
    }

    [Fact]
    public async Task NonPositiveBaselineEfficiency_LeavesThrustEfficiencyUnset()
    {
        using var engine = new HelloblueGKEngine();
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 845_000,
            specificImpulse: 282,
            chamberPressure: 97,
            efficiency: 0);

        var result = await engine.AnalyzeEngineAsync("Merlin", "MultiPhysics", null, baseline);

        result.ThrustAnalysis.MaxThrust.Should().Be(845_000);
        result.ThrustAnalysis.Efficiency.Should().Be(0);
        result.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
    }
}
