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
    public async Task ValidateEngineModel_WithoutRegisteredSample_StaysUnmeasured()
    {
        var simulationResults = new SimulationResults
        {
            Thrust = 1500000,
            SpecificImpulse = 380,
            ChamberPressure = 250,
            ThermalData = new ThermalData
            {
                MaxTemperature = 2800,
                HeatTransferCoefficient = 5000,
                CoolingSystemEfficiency = 0.85
            },
            StructuralData = new StructuralData
            {
                MaxStress = 350e6,
                MaxDisplacement = 0.005,
                SafetyFactor = 1.4
            }
        };

        var report = _validationEngine.ValidateEngineModel("TestEngine", simulationResults);

        AssertUnmeasured(report);
        report.TestData.Thrust.Should().Be(0);
        report.TestData.SpecificImpulse.Should().Be(0);
        report.TestData.ChamberPressure.Should().Be(0);
        report.TestData.TestSource.Should().BeEmpty();
        report.TestData.TestFacility.Should().BeEmpty();
        report.SimulationResults.Thrust.Should().Be(1500000);

        var summary = await _validationEngine.GenerateValidationSummaryAsync();
        summary.AverageAccuracy.Should().Be(0);
        summary.HighestAccuracy.Should().Be(0);
        summary.LowestAccuracy.Should().Be(0);
        summary.IsValid.Should().BeFalse();
        summary.ValidationScore.Should().Be(0);
        (await _validationEngine.IsEngineValidatedAsync("TestEngine")).Should().BeFalse();
    }

    [Fact]
    public void ValidateEngineModel_WithZeroTelemetry_StaysUnmeasured()
    {
        var report = _validationEngine.ValidateEngineModel("ZeroTelemetryEngine", new SimulationResults());

        AssertUnmeasured(report);
    }

    [Fact]
    public void ValidateEngineModel_NamedLikeACatalogEngine_DoesNotUseInventedFacilityData()
    {
        var simulationResults = new SimulationResults
        {
            Thrust = 2200000,
            SpecificImpulse = 350,
            ChamberPressure = 300e6
        };

        var report = _validationEngine.ValidateEngineModel("Raptor", simulationResults);

        AssertUnmeasured(report);
        report.TestData.TestSource.Should().BeEmpty();
        report.TestData.TestFacility.Should().BeEmpty();
        report.TestData.Thrust.Should().Be(0);
    }

    [Fact]
    public void ValidateEngineModel_RegisteredSample_KeepsRelativeComparison()
    {
        var engine = new ValidationEngine();
        var sample = MeasuredSample();
        engine.RegisterTestData("MeasuredEngine", sample);

        var matching = engine.ValidateEngineModel("MeasuredEngine", SimulationMatching(sample));

        matching.TestData.Should().BeSameAs(sample);
        matching.IsValidated.Should().BeTrue();
        matching.OverallAccuracy.Should().Be(1);
        matching.ValidationScore.Should().Be(1);
        matching.ValidationMetrics.ThrustAccuracy.Should().Be(1);
        matching.ValidationMetrics.ISPAccuracy.Should().Be(1);
        matching.ValidationMetrics.ChamberPressureAccuracy.Should().Be(1);
        matching.ValidationMetrics.ThermalAccuracy.Should().Be(1);
        matching.ValidationMetrics.StructuralAccuracy.Should().Be(1);
        matching.ValidationMetrics.OverallAccuracy.Should().Be(1);

        var mismatchedSimulation = SimulationMatching(sample);
        mismatchedSimulation.Thrust = sample.Thrust / 2.0;
        var mismatched = engine.ValidateEngineModel("MeasuredEngine", mismatchedSimulation);

        mismatched.IsValidated.Should().BeFalse();
        mismatched.ValidationMetrics.ThrustAccuracy.Should().Be(0.5);
        mismatched.OverallAccuracy.Should().BeApproximately(0.9, 1e-12);
        mismatched.ValidationScore.Should().BeApproximately(0.9, 1e-12);

        var otherName = engine.ValidateEngineModel("UnregisteredEngine", SimulationMatching(sample));
        AssertUnmeasured(otherName);
    }

    [Fact]
    public void ValidateEngineModel_RegisteredZeroSample_KeepsRelativeComparison()
    {
        var engine = new ValidationEngine();
        var sample = new TestData { EngineModel = "ZeroSample" };
        engine.RegisterTestData("ZeroSample", sample);

        var report = engine.ValidateEngineModel("ZeroSample", new SimulationResults());

        report.TestData.Should().BeSameAs(sample);
        report.IsValidated.Should().BeTrue();
        report.OverallAccuracy.Should().Be(1);
    }

    [Fact]
    public void RegisterTestData_RejectsBlankNameAndNullSample()
    {
        var engine = new ValidationEngine();

        var blank = () => engine.RegisterTestData("  ", new TestData());
        blank.Should().Throw<ArgumentException>();

        var missing = () => engine.RegisterTestData("MeasuredEngine", null!);
        missing.Should().Throw<ArgumentNullException>();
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

    private static void AssertUnmeasured(ValidationReport report)
    {
        report.Should().NotBeNull();
        report.IsValidated.Should().BeFalse();
        report.OverallAccuracy.Should().Be(0);
        report.ValidationScore.Should().Be(0);
        report.ValidationMetrics.ThrustAccuracy.Should().Be(0);
        report.ValidationMetrics.ISPAccuracy.Should().Be(0);
        report.ValidationMetrics.ChamberPressureAccuracy.Should().Be(0);
        report.ValidationMetrics.ThermalAccuracy.Should().Be(0);
        report.ValidationMetrics.StructuralAccuracy.Should().Be(0);
        report.ValidationMetrics.OverallAccuracy.Should().Be(0);
    }

    private static TestData MeasuredSample()
    {
        return new TestData
        {
            EngineModel = "MeasuredEngine",
            Thrust = 2000,
            SpecificImpulse = 300,
            ChamberPressure = 100,
            ThermalData = new ThermalData
            {
                MaxTemperature = 1800,
                HeatTransferCoefficient = 4000,
                CoolingSystemEfficiency = 0.5
            },
            StructuralData = new StructuralData
            {
                MaxStress = 1_000_000,
                MaxDisplacement = 0.01,
                SafetyFactor = 1.2
            },
            TestSource = "Stand measurement",
            TestFacility = "Fixture stand"
        };
    }

    private static SimulationResults SimulationMatching(TestData sample)
    {
        return new SimulationResults
        {
            Thrust = sample.Thrust,
            SpecificImpulse = sample.SpecificImpulse,
            ChamberPressure = sample.ChamberPressure,
            ThermalData = new ThermalData
            {
                MaxTemperature = sample.ThermalData.MaxTemperature,
                HeatTransferCoefficient = sample.ThermalData.HeatTransferCoefficient,
                CoolingSystemEfficiency = sample.ThermalData.CoolingSystemEfficiency
            },
            StructuralData = new StructuralData
            {
                MaxStress = sample.StructuralData.MaxStress,
                MaxDisplacement = sample.StructuralData.MaxDisplacement,
                SafetyFactor = sample.StructuralData.SafetyFactor
            }
        };
    }
}

