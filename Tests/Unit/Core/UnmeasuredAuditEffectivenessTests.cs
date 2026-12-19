using HB_NLP_Research_Lab.Aerospace;
using HB_NLP_Research_Lab.Core;

namespace HelloblueGK.Tests.Unit.Core;

/// <summary>
/// A passing boolean checklist used to stamp Effectiveness values such as 0.99
/// and 0.999. Nothing measured those ratios. Effectiveness stays 0. The overall
/// score is the fraction of assessed objectives the supplied evidence met.
/// </summary>
public class UnmeasuredAuditEffectivenessTests
{
    [Fact]
    public async Task SecurityAudit_WithFullEvidence_DoesNotPublishMeasuredEffectiveness()
    {
        var report = await new SecurityAuditSystem().PerformSecurityAuditAsync(SecurityEvidence());

        report.Controls.Should().HaveCount(8);
        report.Vulnerabilities.Should().BeEmpty();
        report.Controls.Should().OnlyContain(c => c.Effectiveness == 0.0);
        report.OverallSecurity.Should().Be(1.0);
    }

    [Fact]
    public async Task QualityAudit_WithFullEvidence_DoesNotPublishMeasuredEffectiveness()
    {
        var report = await new QualityAssuranceSystem().PerformQualityAuditAsync(QualityEvidence());

        report.Controls.Should().HaveCount(8);
        report.Defects.Should().BeEmpty();
        report.Controls.Should().OnlyContain(c => c.Effectiveness == 0.0);
        report.OverallQuality.Should().Be(1.0);
    }

    [Fact]
    public async Task SecurityAudit_WithOnePassingControl_ScoresTheAssessedFraction()
    {
        var evidence = new AuditEvidence();
        Fill<CryptographicSecurityAudit>(evidence, "Cryptographic");
        evidence.Record("Cryptographic.AlgorithmStrength", "AES-256");

        var report = await new SecurityAuditSystem().PerformSecurityAuditAsync(evidence);

        report.Controls.Should().ContainSingle(c => c.Type == "Cryptographic" && c.Effectiveness == 0.0);
        report.Vulnerabilities.Should().HaveCount(7);
        report.OverallSecurity.Should().Be(1.0 / 8.0);
    }

    [Fact]
    public async Task QualityAudit_WithOnePassingControl_ScoresTheAssessedFraction()
    {
        var evidence = new AuditEvidence();
        Fill<AS9100QualityAudit>(evidence, "AS9100");

        var report = await new QualityAssuranceSystem().PerformQualityAuditAsync(evidence);

        report.Controls.Should().ContainSingle(c => c.Type == "AS9100" && c.Effectiveness == 0.0);
        report.Defects.Should().HaveCount(7);
        report.OverallQuality.Should().Be(1.0 / 8.0);
    }

    [Fact]
    public async Task Readiness_WithFullEvidence_CopiesTheAssessedPassFraction()
    {
        var report = await new AerospaceReadinessAssessment()
            .PerformComprehensiveAssessmentAsync(MissionLevel.Critical, FullAuditEvidence());

        var quality = report.ReadinessCategories.Should()
            .ContainSingle(c => c.Category == ReadinessCategory.Quality)
            .Subject;
        var security = report.ReadinessCategories.Should()
            .ContainSingle(c => c.Category == ReadinessCategory.Security)
            .Subject;

        quality.ReadinessScore.Should().Be(1.0);
        security.ReadinessScore.Should().Be(1.0);
        quality.Details.Should().BeOfType<QualityAuditReport>()
            .Which.Controls.Should().OnlyContain(c => c.Effectiveness == 0.0);
        security.Details.Should().BeOfType<SecurityAuditReport>()
            .Which.Controls.Should().OnlyContain(c => c.Effectiveness == 0.0);
    }

    private static AuditEvidence SecurityEvidence()
    {
        var evidence = new AuditEvidence();
        Fill<CryptographicSecurityAudit>(evidence, "Cryptographic");
        Fill<NetworkSecurityAudit>(evidence, "Network");
        Fill<ApplicationSecurityAudit>(evidence, "Application");
        Fill<PhysicalSecurityAudit>(evidence, "Physical");
        Fill<AccessControlAudit>(evidence, "AccessControl");
        Fill<DataProtectionAudit>(evidence, "DataProtection");
        Fill<IncidentResponseAudit>(evidence, "IncidentResponse");
        Fill<SecurityComplianceAudit>(evidence, "SecurityCompliance");
        evidence.Record("Cryptographic.AlgorithmStrength", "AES-256");
        return evidence;
    }

    private static AuditEvidence QualityEvidence()
    {
        var evidence = new AuditEvidence();
        Fill<AS9100QualityAudit>(evidence, "AS9100");
        Fill<ISO9001QualityAudit>(evidence, "ISO9001");
        Fill<SixSigmaQualityAudit>(evidence, "SixSigma");
        Fill<MissionCriticalQualityAudit>(evidence, "MissionCritical");
        Fill<SoftwareQualityAudit>(evidence, "Software");
        Fill<HardwareQualityAudit>(evidence, "Hardware");
        Fill<ProcessQualityAudit>(evidence, "Process");
        Fill<SupplierQualityAudit>(evidence, "Supplier");
        return evidence;
    }

    private static AuditEvidence FullAuditEvidence()
    {
        var evidence = QualityEvidence();
        Fill<CryptographicSecurityAudit>(evidence, "Cryptographic");
        Fill<NetworkSecurityAudit>(evidence, "Network");
        Fill<ApplicationSecurityAudit>(evidence, "Application");
        Fill<PhysicalSecurityAudit>(evidence, "Physical");
        Fill<AccessControlAudit>(evidence, "AccessControl");
        Fill<DataProtectionAudit>(evidence, "DataProtection");
        Fill<IncidentResponseAudit>(evidence, "IncidentResponse");
        Fill<SecurityComplianceAudit>(evidence, "SecurityCompliance");
        evidence.Record("Cryptographic.AlgorithmStrength", "AES-256");

        Fill<DO178CComplianceCheck>(evidence, "DO178C");
        Fill<NASANPR7150ComplianceCheck>(evidence, "NASANPR7150");
        Fill<ITARComplianceCheck>(evidence, "ITAR");
        Fill<FIPS140ComplianceCheck>(evidence, "FIPS140");
        Fill<MissionCriticalComplianceCheck>(evidence, "MissionCritical");
        Fill<EnvironmentalComplianceCheck>(evidence, "Environmental");
        Fill<ExportControlComplianceCheck>(evidence, "ExportControl");

        evidence
            .Measure("Technical.TechnologyReadinessLevel", 9)
            .Attest("Technical.PerformanceValidation")
            .Attest("Technical.ReliabilityAnalysis")
            .Measure("Safety.SafetyFactor", 4)
            .Measure("Safety.RedundancyLevel", 4)
            .Measure("Safety.FaultTolerance", 1)
            .Measure("Operational.Availability", 1)
            .Measure("Operational.Maintainability", 1)
            .Measure("Operational.Supportability", 1)
            .Attest("Environmental.EnvironmentalCertification")
            .Attest("Environmental.EnergyEfficiency")
            .Attest("Environmental.SustainableMaterials")
            .Attest("Financial.FinancialStability")
            .Measure("Financial.ReturnOnInvestment", 0.25)
            .Measure("Financial.CostEfficiency", 1);

        return evidence;
    }

    private static void Fill<T>(AuditEvidence evidence, string standard)
    {
        foreach (var property in typeof(T).GetProperties())
        {
            var key = $"{standard}.{property.Name}";
            if (property.PropertyType == typeof(bool))
            {
                evidence.Attest(key);
            }
            else if (property.PropertyType == typeof(string))
            {
                evidence.Record(key, "attested");
            }
            else if (property.PropertyType == typeof(double) || property.PropertyType == typeof(int))
            {
                evidence.Measure(key, PassingMeasure(property.Name));
            }
        }
    }

    private static double PassingMeasure(string name) => name switch
    {
        "DefectRate" => 3.4,
        "ProcessVariation" => 0.001,
        "CustomerSatisfaction" => 0.99,
        "CostOfPoorQuality" => 0.01,
        "Reliability" => 0.9999,
        "Availability" => 0.9995,
        "Maintainability" => 0.99,
        "Safety" => 0.99999,
        "FaultTolerance" => 0.9999,
        "MeanTimeBetweenFailures" => 10_000,
        "MeanTimeToRepair" => 1,
        "CodeCoverage" => 0.95,
        "CyclomaticComplexity" => 10,
        "MaintainabilityIndex" => 85,
        "TechnicalDebt" => 0.05,
        "BugDensity" => 0.1,
        "Redundancy" or "RedundancyLevel" => 4,
        "SafetyFactor" => 4,
        "Level" => 2,
        _ => 1
    };
}
