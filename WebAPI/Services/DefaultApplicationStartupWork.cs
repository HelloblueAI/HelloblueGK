using HB_NLP_Research_Lab.Certification;
using HB_NLP_Research_Lab.WebAPI.Data;
using HB_NLP_Research_Lab.WebAPI.Scripts;
using Microsoft.EntityFrameworkCore;

namespace HB_NLP_Research_Lab.WebAPI.Services;

public sealed class DefaultApplicationStartupWork : IApplicationStartupWork
{
    public async Task RunAsync(WebApplication app, CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();

        using var scope = app.Services.CreateScope();
        var logger = scope.ServiceProvider.GetRequiredService<ILogger<Program>>();
        var dbContext = scope.ServiceProvider.GetRequiredService<HelloblueGKDbContext>();
        var requirementsContext = scope.ServiceProvider.GetRequiredService<RequirementsDbContext>();
        var problemReportContext = scope.ServiceProvider.GetRequiredService<ProblemReportDbContext>();
        var configurationContext = scope.ServiceProvider.GetRequiredService<ConfigurationDbContext>();
        var testCoverageContext = scope.ServiceProvider.GetRequiredService<TestCoverageDbContext>();
        var codeReviewContext = scope.ServiceProvider.GetRequiredService<CodeReviewDbContext>();

        try
        {
            await DatabaseInitializer.InitializeAsync(dbContext, logger, cancellationToken);

            try
            {
                await CertificationDatabaseInitializer.InitializeAllAsync(
                    requirementsContext,
                    problemReportContext,
                    configurationContext,
                    testCoverageContext,
                    codeReviewContext,
                    logger,
                    cancellationToken);
                logger.LogInformation("Flight Software Certification systems initialization completed");
            }
            catch (Exception ex)
            {
                logger.LogError(ex, "Failed to initialize certification databases: {Error}", ex.Message);
            }

            try
            {
                await EngineSeeder.SeedEnginesAsync(dbContext, logger, cancellationToken);
            }
            catch (Exception ex)
            {
                logger.LogError(ex, "Failed to seed engines: {Error}", ex.Message);
            }

            await EngineSeeder.ReconcileSeededCatalogAsync(dbContext, logger, cancellationToken);
        }
        catch (Exception ex)
        {
            logger.LogError(
                ex,
                "Failed to initialize database: {Error}. Startup will not become ready.",
                ex.Message);
            throw;
        }

        // In-process workers do not survive restarts. Default age is Zero (immediate
        // fail-close). Multi-replica shared-DB deploys must set
        // BackgroundWork:InterruptedJobMinimumAge (e.g. 00:30:00) so rolling deploys
        // do not kill jobs still executing on peer replicas.
        // Reconciliation failure is readiness-fatal: do not serve with unknown in-flight jobs.
        var interruptedJobMinimumAge = app.Configuration.GetValue(
            "BackgroundWork:InterruptedJobMinimumAge",
            TimeSpan.Zero);
        await BackgroundJobReconciliation.ReconcileInterruptedJobsAsync(
            dbContext,
            logger,
            interruptedJobMinimumAge,
            cancellationToken);
    }
}
