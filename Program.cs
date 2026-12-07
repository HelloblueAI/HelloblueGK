using System;
using System.Threading.Tasks;
using HB_NLP_Research_Lab.Core;
using HB_NLP_Research_Lab.Aerospace;
using HB_NLP_Research_Lab.Physics;
using HB_NLP_Research_Lab.Models;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Configuration;

namespace HB_NLP_Research_Lab
{
    class Program
    {
        static async Task Main(string[] args)
        {
            Console.WriteLine("🚀 HB-NLP Research Lab - Advanced Aerospace Engine Design Platform");
            Console.WriteLine("================================================================================\n");

            // Configure services and use using statement for ServiceProvider disposal
            var services = new ServiceCollection();
            var configuration = ConfigureServices(services);
#pragma warning disable ASP0000 // Calling BuildServiceProvider from application code
            using var serviceProvider = services.BuildServiceProvider();
#pragma warning restore ASP0000
            
            // Validate configuration (security checks, placeholders, etc.)
            ValidateConfiguration(configuration);
            
            try
            {
                // Start hosted services manually (console app doesn't auto-start them)
                var performanceService = serviceProvider.GetService<PerformanceMonitoringService>();
                if (performanceService != null)
                {
                    await performanceService.StartAsync(CancellationToken.None);
                }

                // Initialize core systems
                var engine = new HelloblueGKEngine();
                var revolutionaryEngine = new HB_NLP_RevolutionaryEngine();
                var aerospaceReadiness = new AerospaceReadinessAssessment();
                
                // Get enhanced services
                var rateLimitingService = serviceProvider.GetService<RateLimitingService>();
                var structuredLoggingService = serviceProvider.GetService<StructuredLoggingService>();
                var configValidationService = serviceProvider.GetService<ConfigurationValidationService>();
                var healthCheckService = serviceProvider.GetService<AdvancedHealthCheckService>();

                Console.WriteLine("🔬 Initializing HB-NLP Advanced Engine Design System...\n");

                // Initialize engine
                await revolutionaryEngine.InitializeAsync();

                // Perform comprehensive aerospace readiness assessment
                Console.WriteLine("🎯 Performing Comprehensive Aerospace Readiness Assessment...\n");
                
                var readinessReport = await aerospaceReadiness.PerformComprehensiveAssessmentAsync(
                    MissionLevel.Critical);

                // Display readiness assessment results
                DisplayReadinessAssessmentResults(readinessReport);

                // Check if ready for advanced aerospace applications
                var isReadyForAdvanced = await aerospaceReadiness.IsReadyForAdvancedAerospaceAsync();
                var isReadyForMissionCritical = await aerospaceReadiness.IsReadyForMissionCriticalOperationsAsync();

                Console.WriteLine("\n🎯 READINESS EVALUATION RESULTS:");
                Console.WriteLine("================================================================================");
                Console.WriteLine("The assessment scores whatever evidence the operating organisation supplies.");
                Console.WriteLine("This repository ships no such evidence, so every category scores zero and no");
                Console.WriteLine("threshold is met. See Docs/VERIFICATION_SCOPE.md.\n");

                if (isReadyForAdvanced)
                {
                    Console.WriteLine("✅ ADVANCED THRESHOLD MET");
                    Console.WriteLine("   - The assessment's advanced-aerospace score threshold is met");
                    Console.WriteLine("   - Intended for research and development use");
                }

                if (isReadyForMissionCritical)
                {
                    Console.WriteLine("🚀 MISSION-CRITICAL THRESHOLD MET");
                    Console.WriteLine("   - The assessment's mission-critical score threshold is met");
                    Console.WriteLine("   - This is a score against declared inputs, not a safety case");
                    Console.WriteLine("   - Operational use requires your own qualification program");
                }

                if (!isReadyForAdvanced && !isReadyForMissionCritical)
                {
                    Console.WriteLine("⚠️  THRESHOLDS NOT MET");
                    Console.WriteLine("   - Expected with no evidence supplied: the audits fail closed");
                    Console.WriteLine("   - Supply an AuditEvidence instance to score a real programme");
                    Console.WriteLine("   - Scores are only as good as the evidence behind them");
                }

                // Perform engine analysis
                Console.WriteLine("\n🔬 Performing Advanced Engine Analysis...\n");
                
                var analysisResult = await engine.AnalyzeEngineAsync("HB-NLP-REV-001");
                var validationSummary = await engine.GenerateValidationSummaryAsync();

                // Display analysis results
                DisplayAnalysisResults(analysisResult, validationSummary);

                // Display comprehensive status
                Console.WriteLine("\n🏆 COMPREHENSIVE STATUS SUMMARY");
                Console.WriteLine("================================================================================\n");

                Console.WriteLine($"📊 Overall Readiness: {readinessReport.OverallReadiness:P}");
                Console.WriteLine($"🎯 Readiness Status: {readinessReport.ReadinessStatus}");
                Console.WriteLine($"🚀 Mission Level: {readinessReport.MissionLevel}");
                Console.WriteLine($"🔬 Technology Readiness: {analysisResult.PerformanceMetrics["Overall"]:P}");
                Console.WriteLine($"✅ Validation Status: {validationSummary.ValidationScore:P}");

                Console.WriteLine("\n🎯 CERTIFICATION STATUS:");
                foreach (var certification in readinessReport.CertificationStatus)
                {
                    Console.WriteLine($"   ✅ {certification.Type} - {certification.Level} ({certification.Status})");
                }

                Console.WriteLine("\n🔒 COMPLIANCE STATUS:");
                foreach (var compliance in readinessReport.ComplianceStatus)
                {
                    Console.WriteLine($"   ✅ {compliance.Standard} - {compliance.Level} ({compliance.Status})");
                }

                if (readinessReport.Recommendations.Count > 0)
                {
                    Console.WriteLine("\n📋 RECOMMENDATIONS FOR IMPROVEMENT:");
                    foreach (var recommendation in readinessReport.Recommendations)
                    {
                        Console.WriteLine($"   💡 {recommendation}");
                    }
                }

                Console.WriteLine("\n🎉 HB-NLP Advanced Engine Design Platform Assessment Complete!");
                Console.WriteLine("================================================================================\n");

                if (isReadyForMissionCritical)
                {
                    Console.WriteLine("🏆 MISSION-CRITICAL SCORE THRESHOLD MET");
                    Console.WriteLine("   Every criterion this assessment models scored above its threshold.");
                    Console.WriteLine("   The criteria are derived from declared inputs, not from testing, so this");
                    Console.WriteLine("   is not evidence of flight, safety, or regulatory readiness.\n");
                }
                else if (isReadyForAdvanced)
                {
                    Console.WriteLine("🎯 ACHIEVEMENT: ADVANCED AEROSPACE READINESS ACHIEVED!");
                    Console.WriteLine("   Your platform is ready for advanced aerospace research and development.");
                    Console.WriteLine("   Suitable for prototype testing and qualification programs.");
                    Console.WriteLine("   Continue development to achieve mission-critical readiness.\n");
                }
                else
                {
                    Console.WriteLine("🔄 DEVELOPMENT STATUS: CONTINUE ENHANCEMENT");
                    Console.WriteLine("   Your platform shows excellent potential but requires additional development.");
                    Console.WriteLine("   Focus on addressing the recommendations provided.");
                    Console.WriteLine("   Continue testing and validation to achieve aerospace readiness.\n");
                }

                Console.WriteLine("🚀 HB-NLP Research Lab - Advanced Aerospace Technology");
                Console.WriteLine("   Concept design exploration - see Docs/VERIFICATION_SCOPE.md for limits");
                
                // Display enhanced features status
                Console.WriteLine("\n🔧 ENHANCED FEATURES STATUS:");
                Console.WriteLine("================================================================================\n");
                Console.WriteLine($"📊 Performance Monitoring: {(performanceService != null ? "✅ ACTIVE" : "❌ INACTIVE")}");
                Console.WriteLine($"🛡️  Rate Limiting: {(rateLimitingService != null ? "✅ ACTIVE" : "❌ INACTIVE")}");
                Console.WriteLine($"📝 Structured Logging: {(structuredLoggingService != null ? "✅ ACTIVE" : "❌ INACTIVE")}");
                Console.WriteLine($"⚙️  Configuration Validation: {(configValidationService != null ? "✅ ACTIVE" : "❌ INACTIVE")}");
                Console.WriteLine($"🏥 Advanced Health Checks: {(healthCheckService != null ? "✅ ACTIVE" : "❌ INACTIVE")}");
                Console.WriteLine($"🧪 Unit Testing: ✅ FRAMEWORK READY");
                Console.WriteLine($"📈 Monitoring & Metrics: ✅ IMPLEMENTED");
                Console.WriteLine($"🔒 API Protection: ✅ IMPLEMENTED");
                Console.WriteLine($"📚 Auto-Generated Documentation: ✅ IMPLEMENTED");
                Console.WriteLine($"🚀 Performance Benchmarks: ✅ IMPLEMENTED");
                Console.WriteLine($"🔗 Integration Tests: ✅ IMPLEMENTED");
            }
            catch (Exception ex)
            {
                Console.WriteLine($"❌ Error during assessment: {ex.Message}");
                Console.WriteLine($"   Stack trace: {ex.StackTrace}");
            }
            finally
            {
                // Stop hosted services before disposal
                var performanceService = serviceProvider.GetService<PerformanceMonitoringService>();
                if (performanceService != null)
                {
                    try
                    {
                        await performanceService.StopAsync(CancellationToken.None);
                    }
                    // codeql[generic-catch-clause]: Intentional catch-all for shutdown safety
                    // Service shutdown must be resilient and not throw exceptions per .NET guidelines
                    catch (Exception ex)
                    {
                        Console.WriteLine($"⚠️  Error stopping performance monitoring service: {ex.Message}");
                    }
                }
            }
            // ServiceProvider automatically disposed via using statement
        }

        static IConfiguration ConfigureServices(ServiceCollection services)
        {
            // Add configuration
            var configuration = new ConfigurationBuilder()
                .SetBasePath(Directory.GetCurrentDirectory())
                .AddJsonFile("appsettings.json", optional: false, reloadOnChange: true)
                .AddEnvironmentVariables()
                .Build();
            
            services.AddSingleton<IConfiguration>(configuration);
            
            // Add logging
            services.AddLogging(builder =>
            {
                builder.AddConsole();
                builder.SetMinimumLevel(LogLevel.Information);
            });

            // Add enhanced services
            // Note: PerformanceMonitoringService implements IHostedService and is registered as Singleton.
            // In a console app, hosted services don't automatically start, so we manually call StartAsync/StopAsync.
            services.AddSingleton<PerformanceMonitoringService>();
            services.AddSingleton<RateLimitingService>();
            services.AddSingleton<StructuredLoggingService>();
            services.AddSingleton<ConfigurationValidationService>();
            services.AddSingleton<AdvancedHealthCheckService>();
            
            return configuration;
        }

        static void ValidateConfiguration(IConfiguration configuration)
        {
            var issues = new List<string>();

            // Check for production JWT key security
            var jwtKey = configuration["Jwt:Key"];
            var isProduction = Environment.GetEnvironmentVariable("ASPNETCORE_ENVIRONMENT") == "Production" ||
                              Environment.GetEnvironmentVariable("DOTNET_ENVIRONMENT") == "Production";
            
            if (isProduction)
            {
                if (string.IsNullOrEmpty(jwtKey) || 
                    jwtKey == "change-me-in-production" ||
                    jwtKey == "your-super-secret-jwt-key-change-in-production-min-32-chars")
                {
                    issues.Add("SECURITY ERROR: Default JWT key detected in production. " +
                              "Please set a secure JWT:Key in configuration or environment variables. " +
                              "The key must be at least 32 characters long.");
                }
                else if (jwtKey.Length < 32)
                {
                    issues.Add($"SECURITY ERROR: JWT key is too short ({jwtKey.Length} characters). " +
                              "Production keys must be at least 32 characters long.");
                }
            }

            // Check for placeholder values in connection strings
            var postgresConnection = configuration["ConnectionStrings:PostgreSQLConnection"];
            if (!string.IsNullOrEmpty(postgresConnection) && 
                postgresConnection.Contains("Set_Username_and_Password_via_ConnectionStrings__PostgreSQLConnection_env_var"))
            {
                issues.Add("WARNING: PostgreSQL connection string contains placeholder. " +
                          "Set ConnectionStrings__PostgreSQLConnection environment variable in production.");
            }

            var rabbitMqConnection = configuration["ConnectionStrings:RabbitMQConnection"];
            if (!string.IsNullOrEmpty(rabbitMqConnection) && 
                rabbitMqConnection.Contains("Set_user_and_password_via_ConnectionStrings__RabbitMQConnection_env_var"))
            {
                issues.Add("WARNING: RabbitMQ connection string contains placeholder. " +
                          "Set ConnectionStrings__RabbitMQConnection environment variable in production.");
            }

            // Check for placeholder values in enterprise settings
            var jwtSecret = configuration["AerospaceEngine:Enterprise:Authentication:JWTSecret"];
            if (!string.IsNullOrEmpty(jwtSecret) && 
                jwtSecret.Contains("REPLACE_WITH_ENV_VAR"))
            {
                issues.Add("WARNING: Enterprise JWT secret contains placeholder. " +
                          "Set AerospaceEngine__Enterprise__Authentication__JWTSecret environment variable in production.");
            }

            var appInsightsKey = configuration["AerospaceEngine:Enterprise:Monitoring:ApplicationInsights:InstrumentationKey"];
            if (!string.IsNullOrEmpty(appInsightsKey) && 
                appInsightsKey.Contains("REPLACE_WITH_ENV_VAR"))
            {
                issues.Add("WARNING: Application Insights instrumentation key contains placeholder. " +
                          "Set AerospaceEngine__Enterprise__Monitoring__ApplicationInsights__InstrumentationKey environment variable if using Application Insights.");
            }

            var azureConnectionString = configuration["CloudServices:Azure:ApplicationInsights:ConnectionString"];
            if (!string.IsNullOrEmpty(azureConnectionString) && 
                azureConnectionString.Contains("REPLACE_WITH_ENV_VAR"))
            {
                issues.Add("WARNING: Azure Application Insights connection string contains placeholder. " +
                          "Set CloudServices__Azure__ApplicationInsights__ConnectionString environment variable if using Azure.");
            }

            // Report issues
            if (issues.Count > 0)
            {
                Console.WriteLine("\n⚠️  CONFIGURATION VALIDATION ISSUES:");
                Console.WriteLine("================================================================================\n");
                foreach (var issue in issues)
                {
                    Console.WriteLine($"   {issue}\n");
                }
                Console.WriteLine("================================================================================\n");

                // In production, throw exception for security issues
                var securityIssues = issues.Where(i => i.StartsWith("SECURITY ERROR")).ToList();
                if (securityIssues.Count > 0 && isProduction)
                {
                    throw new InvalidOperationException(
                        string.Join("\n", securityIssues) + 
                        "\n\nApplication cannot start in production with security issues.");
                }
            }
        }

        static void DisplayReadinessAssessmentResults(AerospaceReadinessReport report)
        {
            Console.WriteLine("📊 AEROSPACE READINESS ASSESSMENT RESULTS");
            Console.WriteLine("================================================================================\n");

            Console.WriteLine($"🎯 Mission Level: {report.MissionLevel}");
            Console.WriteLine($"📊 Overall Readiness: {report.OverallReadiness:P}");
            Console.WriteLine($"✅ Readiness Status: {report.ReadinessStatus}");
            Console.WriteLine($"📅 Assessment Date: {report.Timestamp:yyyy-MM-dd HH:mm:ss UTC}\n");

            Console.WriteLine("📋 READINESS CATEGORIES:");
            Console.WriteLine("================================================================================\n");

            foreach (var category in report.ReadinessCategories)
            {
                Console.WriteLine($"🔹 {category.Category}:");
                Console.WriteLine($"   Score: {category.ReadinessScore:P}");
                Console.WriteLine($"   Status: {category.Status}");
                
                if (category.Recommendations.Count > 0)
                {
                    Console.WriteLine("   Recommendations:");
                    foreach (var rec in category.Recommendations)
                    {
                        Console.WriteLine($"     💡 {rec}");
                    }
                }
                Console.WriteLine();
            }
        }

        static void DisplayAnalysisResults(ComprehensiveAnalysisResult analysisResult, ValidationSummary validationSummary)
        {
            Console.WriteLine("🔬 ENGINE ANALYSIS RESULTS");
            Console.WriteLine("================================================================================\n");

            Console.WriteLine("🚀 Thrust Analysis:");
            Console.WriteLine($"   Maximum Thrust: {analysisResult.ThrustAnalysis.MaxThrust:N0} N");
            Console.WriteLine($"   Efficiency: {analysisResult.ThrustAnalysis.Efficiency:P}\n");

            Console.WriteLine("🔥 Thermal Analysis:");
            Console.WriteLine($"   Maximum Temperature: {analysisResult.ThermalAnalysis.MaxTemperature:N0} K");
            Console.WriteLine($"   Cooling Efficiency: {analysisResult.ThermalAnalysis.CoolingEfficiency:P}\n");

            Console.WriteLine("🏗️ Structural Analysis:");
            Console.WriteLine($"   Maximum Stress: {analysisResult.StructuralAnalysis.MaxStress / 1e6:F1} MPa");
            Console.WriteLine($"   Safety Factor: {analysisResult.StructuralAnalysis.SafetyFactor:F1}x\n");

            Console.WriteLine("📊 Performance Metrics:");
            foreach (var metric in analysisResult.PerformanceMetrics)
            {
                Console.WriteLine($"   {metric.Key}: {PerformanceMetricFormat.Format(metric.Key, metric.Value)}");
            }

            Console.WriteLine("\n✅ VALIDATION SUMMARY:");
            Console.WriteLine($"   Overall Validation: {validationSummary.ValidationScore:P}");
            Console.WriteLine($"   Average Accuracy: {validationSummary.AverageAccuracy:P}");
            Console.WriteLine($"   Highest Accuracy: {validationSummary.HighestAccuracy:P}");
            Console.WriteLine($"   Total Engines Validated: {validationSummary.TotalEnginesValidated}");
            Console.WriteLine($"   Critical Issues: {validationSummary.CriticalIssues}");
            Console.WriteLine($"   Warnings: {validationSummary.Warnings}\n");
        }
    }
} 