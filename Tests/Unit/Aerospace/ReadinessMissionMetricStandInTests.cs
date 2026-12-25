using HB_NLP_Research_Lab.Aerospace;
using HB_NLP_Research_Lab.Core;

namespace HelloblueGK.Tests.Unit.Aerospace;

/// <summary>
/// Technical, operational, and financial readiness used to copy Accuracy, Speed,
/// Uptime, Response, ROI, and Efficiency from the mission level onto the category
/// details. Nothing measured those ratios, and the category scores do not read
/// the dictionaries. An empty dictionary means unmeasured. Evidence-backed
/// fields and scores stay.
/// </summary>
public class ReadinessMissionMetricStandInTests
{
    public static TheoryData<MissionLevel> MissionLevels { get; } = new()
    {
        MissionLevel.Research,
        MissionLevel.Prototype,
        MissionLevel.Qualification,
        MissionLevel.Operational,
        MissionLevel.Critical,
        (MissionLevel)99
    };

    [Theory]
    [MemberData(nameof(MissionLevels))]
    public async Task Assessment_DoesNotPublishInventedMissionMetrics(MissionLevel level)
    {
        var report = await new AerospaceReadinessAssessment()
            .PerformComprehensiveAssessmentAsync(level);

        var technical = Category<TechnicalReadinessAssessment>(report, ReadinessCategory.Technical);
        var operational = Category<OperationalReadinessAssessment>(report, ReadinessCategory.Operational);
        var financial = Category<FinancialReadinessAssessment>(report, ReadinessCategory.Financial);

        technical.PerformanceMetrics.Should().BeEmpty();
        operational.OperationalMetrics.Should().BeEmpty();
        financial.FinancialMetrics.Should().BeEmpty();
        report.ReadinessCategories.Should().OnlyContain(category => category.ReadinessScore == 0.0);
    }

    [Fact]
    public async Task EvidencedAssessment_KeepsMeasuredScoresAndLeavesMetricDictionariesEmpty()
    {
        var evidence = new AuditEvidence()
            .Measure("Technical.TechnologyReadinessLevel", 9)
            .Attest("Technical.PerformanceValidation")
            .Attest("Technical.ReliabilityAnalysis")
            .Measure("Operational.Availability", 1)
            .Measure("Operational.Maintainability", 0.5)
            .Measure("Operational.Supportability", 0)
            .Attest("Financial.FinancialStability")
            .Measure("Financial.ReturnOnInvestment", 0.25)
            .Measure("Financial.CostEfficiency", 0.4);

        var subject = new AerospaceReadinessAssessment();
        var report = await subject.PerformComprehensiveAssessmentAsync(MissionLevel.Critical, evidence);

        var technical = Category<TechnicalReadinessAssessment>(report, ReadinessCategory.Technical);
        var operational = Category<OperationalReadinessAssessment>(report, ReadinessCategory.Operational);
        var financial = Category<FinancialReadinessAssessment>(report, ReadinessCategory.Financial);

        technical.PerformanceMetrics.Should().BeEmpty();
        operational.OperationalMetrics.Should().BeEmpty();
        financial.FinancialMetrics.Should().BeEmpty();

        technical.TechnologyReadinessLevel.Should().Be(9);
        technical.PerformanceValidation.Should().BeTrue();
        technical.ReliabilityAnalysis.Should().BeTrue();
        operational.Availability.Should().Be(1);
        operational.Maintainability.Should().Be(0.5);
        operational.Supportability.Should().Be(0);
        financial.FinancialStability.Should().BeTrue();
        financial.ReturnOnInvestment.Should().Be(0.25);
        financial.CostEfficiency.Should().Be(0.4);

        CategoryScore(report, ReadinessCategory.Technical).Should().BeApproximately(
            subject.CalculateTechnicalReadinessScore(technical, MissionLevel.Critical),
            1e-12);
        CategoryScore(report, ReadinessCategory.Operational).Should().BeApproximately(
            subject.CalculateOperationalReadinessScore(operational, MissionLevel.Critical),
            1e-12);
        // Stability 1, ROI 0.25 / 0.25 = 1, cost efficiency 0.4. Average is 0.8.
        CategoryScore(report, ReadinessCategory.Financial).Should().BeApproximately(0.8, 1e-12);
    }

    private static T Category<T>(AerospaceReadinessReport report, ReadinessCategory category)
    {
        var details = report.ReadinessCategories.Single(entry => entry.Category == category).Details;
        return details.Should().BeOfType<T>().Subject;
    }

    private static double CategoryScore(AerospaceReadinessReport report, ReadinessCategory category) =>
        report.ReadinessCategories.Single(entry => entry.Category == category).ReadinessScore;
}
