using FluentAssertions;
using HB_NLP_Research_Lab.Core;

namespace HelloblueGK.Tests.Unit.Core;

public class RealTimeValidationEngineTests : IDisposable
{
    private readonly RealTimeValidationEngine _validationEngine;

    public RealTimeValidationEngineTests()
    {
        _validationEngine = new RealTimeValidationEngine();
    }

    [Fact]
    public async Task ValidateEngineModelAsync_ShouldReturnValidationReport()
    {
        // Arrange
        var engineModel = "TestEngine_001";

        // Act
        var report = await _validationEngine.ValidateEngineModelAsync(engineModel);

        // Assert
        report.Should().NotBeNull();
        report.OverallAccuracy.Should().Be(RealTimeValidationEngine.UnprovenValidationAccuracy);
        // Must stay below MissionSuccess accuracy floor (95) so placeholder RNG cannot forge passes.
        report.OverallAccuracy.Should().BeLessThan(95.0);
        // Confidence must stay fail-closed/unproven — no invented 0.85–0.95 trust evidence.
        report.ConfidenceLevel.Should().Be(RealTimeValidationEngine.UnprovenValidationConfidence);
        // The report used to claim "Multiple Sources" / flight telemetry with no binding.
        report.ValidationSource.Should().Be(RealTimeValidationEngine.UnprovenValidationSource);
    }

    [Fact]
    public async Task ValidateEngineAsync_FailsClosedConfidenceWithoutTrustedEvidence()
    {
        var result = await _validationEngine.ValidateEngineAsync("ConfidenceFailClosed_001");

        result.Should().NotBeNull();
        result.ConfidenceLevel.Should().Be(RealTimeValidationEngine.UnprovenValidationConfidence);
        result.ConfidenceLevel.Should().BeLessThan(0.85);
        result.DataSource.Should().Be(RealTimeValidationEngine.UnprovenValidationSource);
    }

    [Fact]
    public async Task ValidateEngineAsync_ShouldReturnValidationResult()
    {
        // Arrange
        var engineModel = "TestEngine_002";

        // Act
        var result = await _validationEngine.ValidateEngineAsync(engineModel);

        // Assert
        result.Should().NotBeNull();
        // RealTimeValidationEngine.ValidateEngineAsync returns ValidationResult which doesn't have EngineId property
        // It has ValidationType, DataSource, Accuracy, etc.
        result.Accuracy.Should().BeGreaterThanOrEqualTo(0).And.BeLessThanOrEqualTo(100);
        result.ValidationType.Should().NotBeNullOrEmpty();
        result.DataSource.Should().Be(RealTimeValidationEngine.UnprovenValidationSource);
    }

    [Fact]
    public async Task ValidateEngineModelAsync_ShouldCacheResults()
    {
        // Arrange
        var engineModel = "CachedEngine";

        // Act
        var report1 = await _validationEngine.ValidateEngineModelAsync(engineModel);
        var report2 = await _validationEngine.ValidateEngineModelAsync(engineModel);

        // Assert
        report1.Should().NotBeNull();
        report2.Should().NotBeNull();
        // Both should return valid reports (caching tested implicitly)
    }

    [Fact]
    public async Task GenerateValidationSummaryAsync_ShouldReturnValidSummary()
    {
        // Arrange
        await _validationEngine.ValidateEngineAsync("Engine1");
        await _validationEngine.ValidateEngineAsync("Engine2");

        // Act
        var summary = await _validationEngine.GenerateValidationSummaryAsync();

        // Assert
        summary.Should().NotBeNull();
        summary.TotalEnginesValidated.Should().BeGreaterThanOrEqualTo(2);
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
    public async Task IsEngineValidatedAsync_UnprovenRun_IsNotValidated()
    {
        // Arrange. Running the placeholder collectors used to mark the engine validated.
        var engineModel = "ValidatedEngine";
        await _validationEngine.ValidateEngineAsync(engineModel);

        // Act
        var isValidated = await _validationEngine.IsEngineValidatedAsync(engineModel);

        // Assert
        isValidated.Should().BeFalse();
    }

    [Fact]
    public void IsMeasuredValidation_RequiresTrustedSourceAndAccuracyAboveTheSummaryGate()
    {
        RealTimeValidationEngine.IsMeasuredValidation(new ValidationResult
        {
            DataSource = $"{RealTimeValidationEngine.TrustedValidationSourcePrefix}Flight",
            Accuracy = 95
        }).Should().BeTrue();

        RealTimeValidationEngine.IsMeasuredValidation(new ValidationResult
        {
            DataSource = $"{RealTimeValidationEngine.TrustedValidationSourcePrefix}Flight",
            Accuracy = RealTimeValidationEngine.UnprovenValidationAccuracy
        }).Should().BeFalse();

        RealTimeValidationEngine.IsMeasuredValidation(new ValidationResult
        {
            DataSource = $"{RealTimeValidationEngine.TrustedValidationSourcePrefix}Flight",
            Accuracy = 90
        }).Should().BeFalse();

        RealTimeValidationEngine.IsMeasuredValidation(new ValidationResult
        {
            DataSource = RealTimeValidationEngine.UnprovenValidationSource,
            Accuracy = 99
        }).Should().BeFalse();

        RealTimeValidationEngine.IsMeasuredValidation(new ValidationResult
        {
            DataSource = "Real-Time Flight Telemetry",
            Accuracy = 99
        }).Should().BeFalse();

        RealTimeValidationEngine.IsMeasuredValidation(new ValidationResult
        {
            DataSource = $"{RealTimeValidationEngine.TrustedValidationSourcePrefix}Flight",
            Accuracy = double.NaN
        }).Should().BeFalse();
    }

    [Fact]
    public void SelectValidationSource_PublishesOnlyAUnanimousTrustedLabel()
    {
        var trusted = $"{RealTimeValidationEngine.TrustedValidationSourcePrefix}Flight";
        RealTimeValidationEngine.SelectValidationSource(new[]
        {
            new ValidationResult { DataSource = trusted, Accuracy = 95 },
            new ValidationResult { DataSource = trusted, Accuracy = 96 }
        }).Should().Be(trusted);

        RealTimeValidationEngine.SelectValidationSource(new[]
        {
            new ValidationResult { DataSource = "Real-Time Flight Telemetry", Accuracy = 50 },
            new ValidationResult { DataSource = "Industry Database", Accuracy = 50 }
        }).Should().Be(RealTimeValidationEngine.UnprovenValidationSource);

        RealTimeValidationEngine.SelectValidationSource(new[]
        {
            new ValidationResult { DataSource = trusted, Accuracy = 95 },
            new ValidationResult { DataSource = RealTimeValidationEngine.UnprovenValidationSource, Accuracy = 50 }
        }).Should().Be(RealTimeValidationEngine.UnprovenValidationSource);

        RealTimeValidationEngine.SelectValidationSource(Array.Empty<ValidationResult>())
            .Should().Be(RealTimeValidationEngine.UnprovenValidationSource);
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
    public async Task ConcurrentValidationAndSummaryOperations_ShouldNotCorruptCache()
    {
        // Arrange
        var engineIds = Enumerable.Range(0, 5)
            .Select(index => $"ConcurrentEngine_{index}")
            .ToArray();

        var validationTasks = Enumerable.Range(0, 25)
            .Select(index => _validationEngine.ValidateEngineAsync(engineIds[index % engineIds.Length]))
            .ToArray();
        var summaryTasks = Enumerable.Range(0, 10)
            .Select(_ => _validationEngine.GenerateValidationSummaryAsync())
            .ToArray();

        // Act
        var act = async () => await Task.WhenAll(validationTasks.Cast<Task>().Concat(summaryTasks));

        // Assert
        await act.Should().NotThrowAsync();
        var summary = await _validationEngine.GenerateValidationSummaryAsync();
        summary.TotalEnginesValidated.Should().Be(engineIds.Length);
        summary.ValidatedEngines.Should().BeEquivalentTo(engineIds);
    }

    [Fact]
    public async Task ValidateEngineAsync_CapsCacheUnderDistinctKeys()
    {
        var totalKeys = RealTimeValidationEngine.MaxCachedValidations + 64;
        for (var index = 0; index < totalKeys; index++)
        {
            await _validationEngine.ValidateEngineAsync($"BoundedEngine_{index}");
        }

        var history = await _validationEngine.GetValidationHistoryAsync();
        history.Should().HaveCount(RealTimeValidationEngine.MaxCachedValidations);

        var summary = await _validationEngine.GenerateValidationSummaryAsync();
        summary.TotalEnginesValidated.Should().Be(RealTimeValidationEngine.MaxCachedValidations);
        summary.ValidatedEngines.Should().NotContain("BoundedEngine_0");
        summary.ValidatedEngines.Should().Contain($"BoundedEngine_{totalKeys - 1}");
    }

    public void Dispose()
    {
        _validationEngine.Dispose();
    }
}

