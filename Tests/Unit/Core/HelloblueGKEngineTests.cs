using Microsoft.Extensions.Logging;
using Moq;
using FluentAssertions;
using HB_NLP_Research_Lab.Core;
using HB_NLP_Research_Lab.Physics;

namespace HelloblueGK.Tests.Unit.Core;

public class HelloblueGKEngineTests : IDisposable
{
    private readonly HelloblueGKEngine _engine;

    public HelloblueGKEngineTests()
    {
        _engine = new HelloblueGKEngine();
    }


    [Fact]
    public async Task AnalyzeEngineAsync_ShouldReturnComprehensiveAnalysis()
    {
        // Arrange
        var engineModel = "HB-NLP-REV-001";

        // Act
        var result = await _engine.AnalyzeEngineAsync(engineModel);

        // Assert
        result.Should().NotBeNull();
        result.ThrustAnalysis.Should().NotBeNull();
        result.ThermalAnalysis.Should().NotBeNull();
        result.StructuralAnalysis.Should().NotBeNull();
        result.PerformanceMetrics.Should().NotBeEmpty();
        result.MultiPhysicsResult.Should().NotBeNull();
        result.ValidationReport.Should().NotBeNull();
        result.OptimizationResult.Should().NotBeNull();
        result.InnovationReport.Should().NotBeNull();
    }

    [Fact]
    public async Task AnalyzeEngineAsync_KeepsValidationOverallAccuracyFailClosed()
    {
        var result = await _engine.AnalyzeEngineAsync("TestEngine", "CFD");

        // Solver ConvergenceRate may be high, but validation evidence stays unproven
        // until a trusted flight/test binding exists (MissionSuccess accuracy gate).
        result.ConvergenceRate.Should().BeGreaterThan(0);
        result.ValidationReport.OverallAccuracy.Should().Be(RealTimeValidationEngine.UnprovenValidationAccuracy);
        result.ValidationReport.OverallAccuracy.Should().BeLessThan(95.0);
        result.ValidationReport.ValidationSource.Should().Be(RealTimeValidationEngine.UnprovenValidationSource);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_LeavesUnmeasuredThrustUnset()
    {
        // Arrange
        var engineModel = "TestEngine";

        // Act
        var result = await _engine.AnalyzeEngineAsync(engineModel);

        // Assert. No flow or efficiency measurement is attached. 0 means unmeasured.
        result.ThrustAnalysis.MaxThrust.Should().Be(0);
        result.ThrustAnalysis.Efficiency.Should().Be(0);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_ShouldHaveValidThermalAnalysis()
    {
        // Arrange
        var engineModel = "TestEngine";

        // Act
        var result = await _engine.AnalyzeEngineAsync(engineModel);

        // Assert
        result.ThermalAnalysis.MaxTemperature.Should().Be(0);
        result.PerformanceMetrics.Should().NotContainKey("MaxTemperature");
        result.ThermalAnalysis.CoolingEfficiency.Should().Be(0);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_ShouldHaveValidStructuralAnalysis()
    {
        // Arrange
        var engineModel = "TestEngine";

        // Act
        var result = await _engine.AnalyzeEngineAsync(engineModel);

        // Assert
        // No structural measurement is attached. 0 means unmeasured.
        result.StructuralAnalysis.MaxStress.Should().Be(0);
        result.StructuralAnalysis.SafetyFactor.Should().Be(0);
        result.PerformanceMetrics.Should().NotContainKey("MaxStress");
    }

    [Fact]
    public async Task GenerateValidationSummaryAsync_ShouldReturnValidSummary()
    {
        // Act
        var summary = await _engine.GenerateValidationSummaryAsync();

        // Assert
        summary.Should().NotBeNull();
        summary.IsValid.Should().BeFalse();
        summary.ValidationSource.Should().Be("Unproven");
        summary.ValidationScore.Should().BeApproximately(0.5, 0.0001);
        summary.ConfidenceLevel.Should().BeApproximately(0.5, 0.0001);
        summary.CriticalIssues.Should().BeGreaterThanOrEqualTo(0);
        summary.Warnings.Should().BeGreaterThanOrEqualTo(0);
    }

    [Fact]
    public async Task GenerateValidationSummaryAsync_ForNamedModelWithoutTrustedSource_IsFailClosed()
    {
        var summary = await _engine.GenerateValidationSummaryAsync("HB-NLP-REV-001");

        summary.IsValid.Should().BeFalse();
        summary.ValidationSource.Should().Be("Unproven");
        summary.ValidationScore.Should().BeApproximately(0.5, 0.0001);
    }

    [Fact]
    public async Task GetPerformanceMetricsAsync_ShouldReturnValidMetrics()
    {
        // Act
        var metrics = await _engine.GetPerformanceMetricsAsync();

        // Assert
        metrics.Should().NotBeNull();
        metrics.CpuUsage.Should().Be(0);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_ShouldHandleMultipleCalls()
    {
        // Arrange
        var engineModel = "TestEngine";

        // Act
        var result1 = await _engine.AnalyzeEngineAsync(engineModel);
        var result2 = await _engine.AnalyzeEngineAsync(engineModel);

        // Assert
        result1.Should().NotBeNull();
        result2.Should().NotBeNull();
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithCfdType_UsesCfdSolverPath()
    {
        var result = await _engine.AnalyzeEngineAsync(
            "TestEngine",
            "CFD",
            new Dictionary<string, object> { ["iterations"] = 42 });

        result.SimulationType.Should().Be("CFD");
        // Client iterations overrides are ignored — ConvergenceIterations is solver-owned.
        result.Iterations.Should().Be(150);
        result.ThrustAnalysis.MaxThrust.Should().Be(0);
        result.ThermalAnalysis.MaxTemperature.Should().Be(0);
        result.StructuralAnalysis.MaxStress.Should().Be(0);
        result.MultiPhysicsResult.TotalCalculationCount.Should().Be(0);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithThermalType_UsesThermalSolverPath()
    {
        var result = await _engine.AnalyzeEngineAsync("TestEngine", "Thermal");

        result.SimulationType.Should().Be("Thermal");
        result.Iterations.Should().Be(120);
        result.ThermalAnalysis.MaxTemperature.Should().Be(0);
        result.PerformanceMetrics.Should().NotContainKey("MaxTemperature");
        result.ThrustAnalysis.MaxThrust.Should().Be(0);
        result.StructuralAnalysis.MaxStress.Should().Be(0);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithStructuralType_UsesStructuralSolverPath()
    {
        var result = await _engine.AnalyzeEngineAsync("TestEngine", "Structural");

        result.SimulationType.Should().Be("Structural");
        result.Iterations.Should().Be(100);
        result.StructuralAnalysis.MaxStress.Should().Be(0);
        result.StructuralAnalysis.SafetyFactor.Should().Be(0);
        result.PerformanceMetrics.Should().NotContainKey("MaxStress");
        result.ThrustAnalysis.MaxThrust.Should().Be(0);
        result.ThermalAnalysis.MaxTemperature.Should().Be(0);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithCfdParameters_AppliesThrustAndPressureToResults()
    {
        var result = await _engine.AnalyzeEngineAsync(
            "TestEngine",
            "CFD",
            new Dictionary<string, object>
            {
                ["chamberPressure"] = 275.5,
                ["thrust"] = 1234567,
                ["efficiency"] = 0.91,
                ["iterations"] = 88
            });

        result.SimulationType.Should().Be("CFD");
        result.Iterations.Should().Be(150);
        result.ThrustAnalysis.MaxThrust.Should().Be(1234567);
        result.ThrustAnalysis.Efficiency.Should().BeApproximately(0.91, 0.0001);
        result.PerformanceMetrics["ChamberPressure"].Should().Be(275.5);
        result.PerformanceMetrics["Iterations"].Should().Be(150);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithThrustOnly_DoesNotReportThrustAsChamberPressure()
    {
        var result = await _engine.AnalyzeEngineAsync(
            "TestEngine",
            "CFD",
            new Dictionary<string, object>
            {
                ["thrust"] = 1234567,
                ["iterations"] = 40
            });

        result.ThrustAnalysis.MaxThrust.Should().Be(1234567);
        if (result.PerformanceMetrics.TryGetValue("ChamberPressure", out var chamberPressure))
        {
            chamberPressure.Should().NotBe(1234567);
        }
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithThermalParameters_AppliesTemperatureAndCooling()
    {
        var result = await _engine.AnalyzeEngineAsync(
            "TestEngine",
            "Thermal",
            new Dictionary<string, object>
            {
                ["maxTemperature"] = 4100,
                ["coolingEfficiency"] = 0.77,
                ["iterations"] = 55
            });

        result.SimulationType.Should().Be("Thermal");
        result.Iterations.Should().Be(120);
        result.ThermalAnalysis.MaxTemperature.Should().Be(4100);
        result.ThermalAnalysis.CoolingEfficiency.Should().BeApproximately(0.77, 0.0001);
        result.PerformanceMetrics["MaxTemperature"].Should().Be(4100);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithStructuralParameters_AppliesStressButNotClientSafetyFactorOrIterations()
    {
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 1_500_000,
            specificImpulse: 350,
            chamberPressure: 250,
            efficiency: 0.9);

        var honest = await _engine.AnalyzeEngineAsync(
            "TestEngine",
            "Structural",
            new Dictionary<string, object>
            {
                ["maxStress"] = 650e6,
                ["iterations"] = 66
            },
            baseline);
        var forged = await _engine.AnalyzeEngineAsync(
            "TestEngine",
            "Structural",
            new Dictionary<string, object>
            {
                ["maxStress"] = 650e6,
                ["safetyFactor"] = 100.0,
                ["iterations"] = 1
            },
            baseline);

        forged.SimulationType.Should().Be("Structural");
        forged.Iterations.Should().Be(100);
        forged.Iterations.Should().Be(honest.Iterations);
        forged.StructuralAnalysis.MaxStress.Should().Be(650e6);
        forged.StructuralAnalysis.SafetyFactor.Should().BeApproximately(
            honest.StructuralAnalysis.SafetyFactor,
            0.0001);
        forged.StructuralAnalysis.SafetyFactor.Should().BeLessThan(10.0);
        forged.StructuralAnalysis.SafetyFactor.Should().BeApproximately(
            HighPerformanceStructuralSolver.AllowableStressPascals / 650e6,
            1e-9);
        forged.PerformanceMetrics["MaxStress"].Should().Be(650e6);
    }

    /// <summary>
    /// The structural solver used to return safety factor 1.5 for every engine. Baseline
    /// application replaced MaxStress from chamber pressure and left that 1.5 in place, so a
    /// 300 bar engine and a 97 bar engine published the same margin. Simulations persist that
    /// factor next to maxStress.
    /// </summary>
    [Fact]
    public async Task AnalyzeEngineAsync_SafetyFactorFallsAsChamberPressureRises()
    {
        var merlin = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 845_000,
            specificImpulse: 282,
            chamberPressure: 97,
            efficiency: 0.9);
        var raptor = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 2_200_000,
            specificImpulse: 330,
            chamberPressure: 300,
            efficiency: 0.9);

        var merlinResult = await _engine.AnalyzeEngineAsync("Merlin", "Structural", null, merlin);
        var raptorResult = await _engine.AnalyzeEngineAsync("Raptor", "Structural", null, raptor);

        raptorResult.StructuralAnalysis.MaxStress.Should().BeGreaterThan(
            merlinResult.StructuralAnalysis.MaxStress);
        raptorResult.StructuralAnalysis.MaxStress.Should().BeApproximately(300 * 2.67e6, 1);
        raptorResult.StructuralAnalysis.SafetyFactor.Should().BeLessThan(
            merlinResult.StructuralAnalysis.SafetyFactor);
        raptorResult.StructuralAnalysis.SafetyFactor.Should().BeApproximately(
            HighPerformanceStructuralSolver.SafetyFactorForStress(raptorResult.StructuralAnalysis.MaxStress),
            1e-9);
        merlinResult.StructuralAnalysis.SafetyFactor.Should().BeGreaterThan(1);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_StressAboveAllowable_ReportsSafetyFactorBelowOne()
    {
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 1_500_000,
            specificImpulse: 350,
            chamberPressure: 250,
            efficiency: 0.9);

        var result = await _engine.AnalyzeEngineAsync(
            "Overstressed",
            "Structural",
            new Dictionary<string, object>
            {
                ["maxStress"] = HighPerformanceStructuralSolver.AllowableStressPascals * 2
            },
            baseline);

        result.StructuralAnalysis.SafetyFactor.Should().BeApproximately(0.5, 1e-9);
        result.StructuralAnalysis.SafetyFactor.Should().BeLessThan(1);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_NonPositiveStress_ReportsNoSafetyMargin()
    {
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 1_500_000,
            specificImpulse: 350,
            chamberPressure: 250,
            efficiency: 0.9);

        var result = await _engine.AnalyzeEngineAsync(
            "Unstressed",
            "Structural",
            new Dictionary<string, object> { ["maxStress"] = 0.0 },
            baseline);

        result.StructuralAnalysis.MaxStress.Should().Be(0);
        result.StructuralAnalysis.SafetyFactor.Should().Be(0);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithBaselineDesign_UsesEngineCharacteristicsForMultiPhysics()
    {
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 2_500_000,
            specificImpulse: 420,
            chamberPressure: 300,
            efficiency: 0.93);

        var withBaseline = await _engine.AnalyzeEngineAsync(
            "BaselineEngine",
            "MultiPhysics",
            parameters: null,
            baseline);
        var withDefaults = await _engine.AnalyzeEngineAsync(
            "DefaultEngine",
            "MultiPhysics",
            parameters: null);

        withBaseline.SimulationType.Should().Be("MultiPhysics");
        withBaseline.OptimizationResult.OriginalParameters.Thrust.Should().Be(2_500_000);
        withBaseline.OptimizationResult.OriginalParameters.SpecificImpulse.Should().Be(420);
        withDefaults.OptimizationResult.OriginalParameters.Thrust.Should().Be(1_500_000);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithBaselineDesign_DifferentiatesCfdThermalStructuralPhysics()
    {
        var raptor = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 2_200_000,
            specificImpulse: 350,
            chamberPressure: 300,
            efficiency: 0.95);
        var merlin = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 845_000,
            specificImpulse: 282,
            chamberPressure: 97,
            efficiency: 0.88);

        var raptorCfd = await _engine.AnalyzeEngineAsync("Raptor", "CFD", null, raptor);
        var merlinCfd = await _engine.AnalyzeEngineAsync("Merlin", "CFD", null, merlin);
        var raptorThermal = await _engine.AnalyzeEngineAsync("Raptor", "Thermal", null, raptor);
        var merlinThermal = await _engine.AnalyzeEngineAsync("Merlin", "Thermal", null, merlin);
        var raptorStructural = await _engine.AnalyzeEngineAsync("Raptor", "Structural", null, raptor);
        var merlinStructural = await _engine.AnalyzeEngineAsync("Merlin", "Structural", null, merlin);

        raptorCfd.ThrustAnalysis.MaxThrust.Should().Be(2_200_000);
        merlinCfd.ThrustAnalysis.MaxThrust.Should().Be(845_000);
        raptorCfd.ThrustAnalysis.Efficiency.Should().BeApproximately(0.95, 0.0001);
        merlinCfd.ThrustAnalysis.Efficiency.Should().BeApproximately(0.88, 0.0001);
        raptorCfd.PerformanceMetrics["ChamberPressure"].Should().Be(300);
        merlinCfd.PerformanceMetrics["ChamberPressure"].Should().Be(97);

        raptorThermal.ThermalAnalysis.MaxTemperature
            .Should().BeGreaterThan(merlinThermal.ThermalAnalysis.MaxTemperature);
        raptorStructural.StructuralAnalysis.MaxStress
            .Should().BeGreaterThan(merlinStructural.StructuralAnalysis.MaxStress);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithClientAccuracyParameter_DoesNotOverwriteSolverTrustMetrics()
    {
        var baseline = HelloblueGKEngine.CreateDesignParametersFromEngine(
            thrust: 1_500_000,
            specificImpulse: 350,
            chamberPressure: 250,
            efficiency: 0.9);

        var forged = await _engine.AnalyzeEngineAsync(
            "TrustEngine",
            "CFD",
            new Dictionary<string, object>
            {
                ["accuracy"] = 0.01,
                ["efficiency"] = 0.5
            },
            baseline);
        var honest = await _engine.AnalyzeEngineAsync(
            "TrustEngine",
            "CFD",
            parameters: null,
            baseline);

        forged.ThrustAnalysis.Efficiency.Should().BeApproximately(0.5, 0.0001);
        forged.ConvergenceRate.Should().BeApproximately(honest.ConvergenceRate, 0.0001);
        // Placeholder solvers report UnprovenSolverAccuracy (50%) — not hardcoded 99.x.
        forged.ConvergenceRate.Should().BeApproximately(
            HighPerformanceCFDSolver.UnprovenSolverAccuracy / 100.0,
            0.0001);
        forged.ConvergenceRate.Should().BeLessThan(0.9);
    }

    [Fact]
    public async Task AnalyzeEngineAsync_WithCancelledToken_ThrowsOperationCanceled()
    {
        using var cts = new CancellationTokenSource();
        await cts.CancelAsync();

        var act = async () => await _engine.AnalyzeEngineAsync(
            "CancelEngine",
            "CFD",
            parameters: null,
            baselineDesign: null,
            cts.Token);

        await act.Should().ThrowAsync<OperationCanceledException>();
    }

    [Fact]
    public void Dispose_ShouldNotThrow()
    {
        // Act
        var action = () => _engine.Dispose();

        // Assert
        action.Should().NotThrow();
    }

    public void Dispose()
    {
        _engine?.Dispose();
    }
}

