using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Logging;
using Moq;
using FluentAssertions;
using HB_NLP_Research_Lab.Core;

namespace HelloblueGK.Tests.Unit.Core;

public class AdvancedHealthCheckServiceTests
{
    private readonly Mock<ILogger<AdvancedHealthCheckService>> _mockLogger;
    private readonly Mock<PerformanceMonitoringService> _mockPerformanceService;
    private readonly Mock<RateLimitingService> _mockRateLimitingService;
    private readonly Mock<ConfigurationValidationService> _mockConfigValidation;
    private readonly Mock<StructuredLoggingService> _mockStructuredLogging;
    private readonly AdvancedHealthCheckService _service;

    public AdvancedHealthCheckServiceTests()
    {
        _mockLogger = new Mock<ILogger<AdvancedHealthCheckService>>();
        _mockPerformanceService = new Mock<PerformanceMonitoringService>(Mock.Of<ILogger<PerformanceMonitoringService>>());
        _mockRateLimitingService = new Mock<RateLimitingService>(Mock.Of<ILogger<RateLimitingService>>());
        
        var mockConfig = new Mock<Microsoft.Extensions.Configuration.IConfiguration>();
        _mockConfigValidation = new Mock<ConfigurationValidationService>(
            mockConfig.Object, 
            Mock.Of<ILogger<ConfigurationValidationService>>());
            
        _mockStructuredLogging = new Mock<StructuredLoggingService>(Mock.Of<ILogger<StructuredLoggingService>>());

        _service = new AdvancedHealthCheckService(
            _mockLogger.Object,
            _mockPerformanceService.Object,
            _mockRateLimitingService.Object,
            _mockConfigValidation.Object,
            _mockStructuredLogging.Object);
    }

    [Fact]
    public async Task GetSystemHealthAsync_ShouldReturnHealthReport()
    {
        // Act
        var report = await _service.GetSystemHealthAsync();

        // Assert
        report.Should().NotBeNull();
        report.OverallStatus.Should().BeOneOf(
            AdvancedHealthStatus.Healthy,
            AdvancedHealthStatus.Degraded,
            AdvancedHealthStatus.Unhealthy);
        report.Timestamp.Should().BeCloseTo(DateTime.UtcNow, TimeSpan.FromMinutes(1));
    }

    [Fact]
    public async Task GetSystemHealthAsync_ShouldIncludeAllComponents()
    {
        // Act
        var report = await _service.GetSystemHealthAsync();

        // Assert
        report.SystemResources.Should().NotBeNull();
        report.ApplicationHealth.Should().NotBeNull();
        report.ExternalDependencies.Should().NotBeNull();
        report.PerformanceHealth.Should().NotBeNull();
        report.SecurityHealth.Should().NotBeNull();
        report.ConfigurationHealth.Should().NotBeNull();
    }

    [Fact]
    public async Task GetSystemHealthAsync_ShouldHaveValidMetrics()
    {
        // Arrange - Use real performance service and record some metrics
        var realPerformanceService = new PerformanceMonitoringService(Mock.Of<ILogger<PerformanceMonitoringService>>());
        realPerformanceService.RecordMetric("TestMetric", 10.0, "TestCategory");
        
        var realService = new AdvancedHealthCheckService(
            _mockLogger.Object,
            realPerformanceService,
            _mockRateLimitingService.Object,
            _mockConfigValidation.Object,
            _mockStructuredLogging.Object);

        // Act
        var report = await realService.GetSystemHealthAsync();

        // Assert
        report.SystemResources.Metrics.Should().NotBeEmpty("System resources should always have metrics");
        report.ApplicationHealth.Metrics.Should().NotBeEmpty("Application health should have metrics");
        report.PerformanceHealth.Metrics.Should().NotBeEmpty("Performance health should have metrics");
    }

    [Fact]
    public async Task GetSystemHealthAsync_InvalidConfiguration_IsUnhealthy()
    {
        var configuration = new ConfigurationBuilder()
            .AddInMemoryCollection(new Dictionary<string, string?>
            {
                ["EngineConfiguration:DefaultEngineType"] = "HelloblueGK",
                ["EngineConfiguration:DefaultEfficiency"] = "0.92",
                ["EngineConfiguration:MaxSimulationTime"] = "900",
                ["DefaultRateLimit"] = "0"
            })
            .Build();
        var configValidation = new ConfigurationValidationService(
            configuration,
            Mock.Of<ILogger<ConfigurationValidationService>>());

        var configurationHealth = await configValidation.GetConfigurationHealthAsync();
        configurationHealth.IsHealthy.Should().BeFalse();
        configurationHealth.ErrorCount.Should().BeGreaterThan(0);

        var service = new AdvancedHealthCheckService(
            _mockLogger.Object,
            _mockPerformanceService.Object,
            _mockRateLimitingService.Object,
            configValidation,
            _mockStructuredLogging.Object);

        var report = await service.GetSystemHealthAsync();

        report.ConfigurationHealth.IsHealthy.Should().BeFalse();
        report.OverallStatus.Should().Be(AdvancedHealthStatus.Unhealthy);
    }
}

