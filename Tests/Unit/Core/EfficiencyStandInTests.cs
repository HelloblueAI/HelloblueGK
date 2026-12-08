using System.Collections.Generic;
using System.Threading.Tasks;
using HB_NLP_Research_Lab.Core;

namespace HelloblueGK.Tests.Unit.Core;

/// <summary>
/// Thrust efficiency and cooling efficiency used to copy
/// <see cref="HighPerformanceCFDSolver.UnprovenSolverAccuracy"/> (50) when no
/// baseline and no request replaced them. A supplied baseline whose efficiency
/// was not positive then substituted 0.85, which published cooling efficiency
/// 0.85 and a synthesized chamber and nozzle temperature. Nothing measured
/// that ratio, and simulation results persist both fields. They stay 0.
/// 0 means unmeasured. Heat transfer rate from a positive baseline thrust
/// stays. ConvergenceRate and validation overall accuracy stay the unproven
/// trust signal. A request and a positive design baseline still replace the
/// field they own.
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
        // 2500 + 0.93 * 1500, then scaled by clamp(300 / 250, 0.5, 1.5) = 1.2.
        result.ThermalAnalysis.MaxTemperature.Should().BeApproximately(4674, 0.0001);
        result.PerformanceMetrics["MaxTemperature"].Should().BeApproximately(4674, 0.0001);
        result.MultiPhysicsResult.ThermalResult.HeatTransferEfficiency.Should().BeApproximately(93, 0.0001);
        result.MultiPhysicsResult.ThermalResult.TemperatureDistribution["chamber"]
            .Should().BeApproximately(4674, 0.0001);
        result.MultiPhysicsResult.ThermalResult.TemperatureDistribution["nozzle"]
            .Should().BeApproximately(4674 * 0.8, 0.0001);
        result.MultiPhysicsResult.ThermalResult.HeatTransferRate.Should().Be(2_200_000 * 2.5);
        result.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
        result.ValidationReport.OverallAccuracy.Should().Be(
            RealTimeValidationEngine.UnprovenValidationAccuracy);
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
        result.ThermalAnalysis.CoolingEfficiency.Should().Be(0);
        result.ThermalAnalysis.MaxTemperature.Should().Be(0);
        result.PerformanceMetrics.Should().NotContainKey("MaxTemperature");
        result.MultiPhysicsResult.ThermalResult.HeatTransferEfficiency.Should().Be(0);
        result.MultiPhysicsResult.ThermalResult.TemperatureDistribution.Should().BeEmpty();
        result.MultiPhysicsResult.ThermalResult.HeatTransferRate.Should().Be(845_000 * 2.5);
        result.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
        result.ValidationReport.OverallAccuracy.Should().Be(
            RealTimeValidationEngine.UnprovenValidationAccuracy);
    }

    [Fact]
    public async Task NegativeBaselineEfficiency_LeavesCoolingAndTemperatureUnset()
    {
        using var engine = new HelloblueGKEngine();
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 0,
            specificImpulse: 282,
            chamberPressure: 97,
            efficiency: -0.2);

        var result = await engine.AnalyzeEngineAsync("Merlin", "MultiPhysics", null, baseline);

        result.ThermalAnalysis.CoolingEfficiency.Should().Be(0);
        result.ThermalAnalysis.MaxTemperature.Should().Be(0);
        result.PerformanceMetrics.Should().NotContainKey("MaxTemperature");
        result.MultiPhysicsResult.ThermalResult.HeatTransferEfficiency.Should().Be(0);
        result.MultiPhysicsResult.ThermalResult.HeatTransferRate.Should().Be(0);
        result.MultiPhysicsResult.ThermalResult.TemperatureDistribution.Should().BeEmpty();
        result.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
    }

    [Fact]
    public async Task ZeroEfficiencyBaseline_CoolingRequestStillReplacesCoolingEfficiency()
    {
        using var engine = new HelloblueGKEngine();
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 845_000,
            specificImpulse: 282,
            chamberPressure: 97,
            efficiency: 0);

        var result = await engine.AnalyzeEngineAsync(
            "Merlin",
            "MultiPhysics",
            new Dictionary<string, object> { ["coolingEfficiency"] = 0.77 },
            baseline);

        result.ThermalAnalysis.CoolingEfficiency.Should().BeApproximately(0.77, 0.0001);
        result.ThermalAnalysis.MaxTemperature.Should().Be(0);
        result.PerformanceMetrics.Should().NotContainKey("MaxTemperature");
        result.MultiPhysicsResult.ThermalResult.TemperatureDistribution.Should().BeEmpty();
        result.MultiPhysicsResult.ThermalResult.HeatTransferRate.Should().Be(845_000 * 2.5);
        result.ThrustAnalysis.Efficiency.Should().Be(0);
    }

    [Fact]
    public async Task ZeroEfficiencyBaseline_MaxTemperatureRequestDoesNotKeepSynthesizedNozzle()
    {
        using var engine = new HelloblueGKEngine();
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 845_000,
            specificImpulse: 282,
            chamberPressure: 97,
            efficiency: 0);

        var result = await engine.AnalyzeEngineAsync(
            "Merlin",
            "MultiPhysics",
            new Dictionary<string, object> { ["maxTemperature"] = 4100 },
            baseline);

        result.ThermalAnalysis.MaxTemperature.Should().Be(4100);
        result.ThermalAnalysis.CoolingEfficiency.Should().Be(0);
        result.PerformanceMetrics["MaxTemperature"].Should().Be(4100);
        result.MultiPhysicsResult.ThermalResult.TemperatureDistribution["chamber"].Should().Be(4100);
        result.MultiPhysicsResult.ThermalResult.TemperatureDistribution.Should().NotContainKey("nozzle");
        result.MultiPhysicsResult.ThermalResult.HeatTransferEfficiency.Should().Be(0);
        result.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
    }
}
