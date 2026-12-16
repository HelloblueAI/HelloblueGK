using System.Reflection;
using FluentAssertions;
using HB_NLP_Research_Lab.Core;

namespace HelloblueGK.Tests.Unit.Core;

public class ValidationEngineTests
{
    private readonly ValidationEngine _validationEngine;

    public ValidationEngineTests()
    {
        _validationEngine = new ValidationEngine();
    }

    [Fact]
    public async Task ValidateEngineAsync_ShouldReturnValidationResult()
    {
        // Arrange
        var engineModel = "TestEngine_001";

        // Act
        var result = await _validationEngine.ValidateEngineAsync(engineModel);

        // Assert
        result.Should().NotBeNull();
        result.EngineId.Should().Be(engineModel);
        result.TestResults.Should().NotBeNull();
    }

    [Fact]
    public async Task ValidateEngineAsync_DoesNotPublishUnmeasuredAccuracy()
    {
        var result = await _validationEngine.ValidateEngineAsync("UnmeasuredEngine");

        result.ValidationStatus.Should().NotBe("Validated");
        result.Accuracy.Should().Be(0);
        result.TestResults.Should().BeEmpty();
        result.TestResults.Values.Should().NotContain(95.9);

        (await _validationEngine.IsEngineValidatedAsync("UnmeasuredEngine")).Should().BeFalse();

        var summary = await _validationEngine.GenerateValidationSummaryAsync();
        summary.IsValid.Should().BeFalse();
        summary.AverageAccuracy.Should().Be(0);
        summary.HighestAccuracy.Should().Be(0);
        summary.LowestAccuracy.Should().Be(0);
        summary.ValidationScore.Should().Be(0);
    }

    [Fact]
    public async Task GenerateValidationSummaryAsync_ShouldReturnValidSummary()
    {
        // Act
        var summary = await _validationEngine.GenerateValidationSummaryAsync();

        // Assert
        summary.Should().NotBeNull();
        summary.TotalEnginesValidated.Should().BeGreaterThanOrEqualTo(0);
        summary.AverageAccuracy.Should().BeGreaterThanOrEqualTo(0).And.BeLessThanOrEqualTo(100);
    }

    [Fact]
    public async Task GetValidationHistoryAsync_ShouldReturnHistory()
    {
        // Arrange
        await _validationEngine.ValidateEngineAsync("Engine1");
        await _validationEngine.ValidateEngineAsync("Engine2");

        // Act
        var history = await _validationEngine.GetValidationHistoryAsync();

        // Assert
        history.Should().NotBeNull();
        history.Should().HaveCountGreaterThanOrEqualTo(2);
    }

    [Fact]
    public async Task IsEngineValidatedAsync_WithoutMeasuredEvidence_ShouldReturnFalse()
    {
        var engineModel = "ValidatedEngine";
        await _validationEngine.ValidateEngineAsync(engineModel);

        var isValidated = await _validationEngine.IsEngineValidatedAsync(engineModel);

        isValidated.Should().BeFalse();
    }

    [Fact]
    public async Task IsEngineValidatedAsync_ShouldReturnFalseForUnvalidatedEngine()
    {
        // Arrange
        var engineModel = "UnvalidatedEngine";

        // Act
        var isValidated = await _validationEngine.IsEngineValidatedAsync(engineModel);

        // Assert
        isValidated.Should().BeFalse();
    }

    [Fact]
    public void ValidateEngineModel_ShouldReturnValidationReport()
    {
        // Arrange
        var engineModel = "TestEngine";
        var simulationResults = new SimulationResults
        {
            Thrust = 1500000,
            SpecificImpulse = 380,
            ChamberPressure = 250
        };

        // Act
        var report = _validationEngine.ValidateEngineModel(engineModel, simulationResults);

        // Assert
        report.Should().NotBeNull();
        report.OverallAccuracy.Should().BeGreaterThanOrEqualTo(0).And.BeLessThanOrEqualTo(100);
    }

    [Fact]
    public void ValidateEngineModel_WithZeroTelemetry_ShouldReturnFiniteAccuracyMetrics()
    {
        // Arrange
        var simulationResults = new SimulationResults();

        // Act
        var report = _validationEngine.ValidateEngineModel("ZeroTelemetryEngine", simulationResults);

        // Assert
        report.ValidationMetrics.ThrustAccuracy.Should().BeInRange(0.0, 1.0);
        report.ValidationMetrics.ISPAccuracy.Should().BeInRange(0.0, 1.0);
        report.ValidationMetrics.ChamberPressureAccuracy.Should().BeInRange(0.0, 1.0);
        report.ValidationMetrics.ThermalAccuracy.Should().BeInRange(0.0, 1.0);
        report.ValidationMetrics.StructuralAccuracy.Should().BeInRange(0.0, 1.0);
        report.ValidationMetrics.OverallAccuracy.Should().BeInRange(0.0, 1.0);
        double.IsNaN(report.ValidationMetrics.OverallAccuracy).Should().BeFalse();
        double.IsInfinity(report.ValidationMetrics.OverallAccuracy).Should().BeFalse();
    }

    [Fact]
    public void GenerateValidationSummary_WithNoResults_ShouldReturnEmptySummary()
    {
        // Act
        var summary = _validationEngine.GenerateValidationSummary();

        // Assert
        summary.TotalEnginesValidated.Should().Be(0);
        summary.AverageAccuracy.Should().Be(0.0);
        summary.HighestAccuracy.Should().Be(0.0);
        summary.LowestAccuracy.Should().Be(0.0);
        summary.ValidatedEngines.Should().BeEmpty();
        summary.IsValid.Should().BeFalse();
    }

    [Fact]
    public async Task ValidateEngineAsync_CapsHistoryUnderConcurrentLoad()
    {
        var engine = new ValidationEngine();
        var tasks = Enumerable.Range(0, ValidationEngine.MaxValidationHistoryEntries + 64)
            .Select(index => engine.ValidateEngineAsync($"Engine_{index}"))
            .ToArray();

        await Task.WhenAll(tasks);

        var history = await engine.GetValidationHistoryAsync();
        history.Should().HaveCount(ValidationEngine.MaxValidationHistoryEntries);

        var summary = await engine.GenerateValidationSummaryAsync();
        summary.TotalEnginesValidated.Should().Be(ValidationEngine.MaxValidationHistoryEntries);
    }

    [Fact]
    public async Task GenerateValidationSummaryAsync_PerfectRatio_MeetsReportGate()
    {
        var engine = new ValidationEngine();
        SeedOverall(engine, "PerfectEngine", 1.0);

        var summary = await engine.GenerateValidationSummaryAsync();

        summary.AverageAccuracy.Should().Be(1.0);
        summary.HighestAccuracy.Should().Be(1.0);
        summary.LowestAccuracy.Should().Be(1.0);
        summary.ValidationScore.Should().Be(1.0);
        summary.IsValid.Should().BeTrue();
    }

    [Fact]
    public async Task GenerateValidationSummaryAsync_ReportGate_IsInclusive()
    {
        var engine = new ValidationEngine();
        SeedOverall(engine, "GateEngine", 0.99);

        var summary = await engine.GenerateValidationSummaryAsync();

        summary.AverageAccuracy.Should().Be(0.99);
        summary.ValidationScore.Should().Be(0.99);
        summary.IsValid.Should().BeTrue();
    }

    [Fact]
    public async Task GenerateValidationSummaryAsync_BelowReportGate_StaysInvalid()
    {
        var engine = new ValidationEngine();
        SeedOverall(engine, "ShortEngine", 0.989);

        var summary = await engine.GenerateValidationSummaryAsync();

        summary.AverageAccuracy.Should().Be(0.989);
        summary.ValidationScore.Should().Be(0.989);
        summary.IsValid.Should().BeFalse();
    }

    [Fact]
    public async Task GenerateValidationSummaryAsync_MixedRatios_UseTheAverage()
    {
        var engine = new ValidationEngine();
        SeedOverall(engine, "PerfectEngine", 1.0);
        SeedOverall(engine, "MissEngine", 0.0);

        var summary = await engine.GenerateValidationSummaryAsync();

        summary.AverageAccuracy.Should().Be(0.5);
        summary.HighestAccuracy.Should().Be(1.0);
        summary.LowestAccuracy.Should().Be(0.0);
        summary.ValidationScore.Should().Be(0.5);
        summary.IsValid.Should().BeFalse();
    }

    [Theory]
    [InlineData(double.NaN)]
    [InlineData(double.PositiveInfinity)]
    [InlineData(double.NegativeInfinity)]
    public async Task GenerateValidationSummaryAsync_NonFiniteRatio_StaysInvalid(double overall)
    {
        var engine = new ValidationEngine();
        SeedOverall(engine, "NonFiniteEngine", overall);

        var summary = await engine.GenerateValidationSummaryAsync();

        summary.AverageAccuracy.Should().Be(0);
        summary.ValidationScore.Should().Be(0);
        summary.IsValid.Should().BeFalse();
    }

    [Fact]
    public void GenerateValidationSummary_PerfectRatio_MeetsReportGate()
    {
        var engine = new ValidationEngine();
        SeedOverall(engine, "PerfectEngine", 1.0);

        var summary = engine.GenerateValidationSummary();

        summary.AverageAccuracy.Should().Be(1.0);
        summary.ValidationScore.Should().Be(1.0);
        summary.IsValid.Should().BeTrue();
    }

    [Fact]
    public void GenerateValidationSummary_BelowReportGate_StaysInvalid()
    {
        var engine = new ValidationEngine();
        SeedOverall(engine, "ShortEngine", 0.989);

        var summary = engine.GenerateValidationSummary();

        summary.AverageAccuracy.Should().Be(0.989);
        summary.ValidationScore.Should().Be(0.989);
        summary.IsValid.Should().BeFalse();
    }

    private static void SeedOverall(ValidationEngine engine, string engineId, double overall)
    {
        var result = new ValidationResult
        {
            EngineId = engineId,
            TestResults = new Dictionary<string, double>
            {
                ["Overall"] = overall
            }
        };

        var field = typeof(ValidationEngine).GetField(
            "_validationResults",
            BindingFlags.Instance | BindingFlags.NonPublic);
        var results = (List<ValidationResult>)field!.GetValue(engine)!;
        results.Add(result);
    }
}

