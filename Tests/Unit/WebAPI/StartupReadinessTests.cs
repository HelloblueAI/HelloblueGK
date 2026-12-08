using System.Net;
using System.Text.Json;
using HB_NLP_Research_Lab.WebAPI.Services;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.Extensions.Hosting;

namespace HelloblueGK.Tests.Unit.WebAPI;

public sealed class StartupReadinessTests
{
    [Fact]
    public async Task Health_ReturnsOkWhileStartupInitializationIsPending()
    {
        var startupWork = new BlockingApplicationStartupWork();
        await using var factory = CreateFactory(startupWork, Environments.Production);

        using var client = factory.CreateClient(new WebApplicationFactoryClientOptions
        {
            AllowAutoRedirect = false
        });

        var healthWhilePending = await client.GetAsync("/Health");
        healthWhilePending.StatusCode.Should().Be(HttpStatusCode.OK);

        var payload = await healthWhilePending.Content.ReadAsStringAsync();
        using var document = JsonDocument.Parse(payload);
        document.RootElement.GetProperty("status").GetString().Should().Be("Healthy");

        startupWork.Release();
        await startupWork.WaitForCompletionAsync();

        var rootAfterReady = await client.GetAsync("/");
        rootAfterReady.StatusCode.Should().Be(HttpStatusCode.OK);
    }

    [Fact]
    public async Task NonHealthRoutes_ReturnServiceUnavailableWithRetryAfterUntilReady_ThenSucceed()
    {
        var startupWork = new BlockingApplicationStartupWork();
        await using var factory = CreateFactory(startupWork, Environments.Production);

        using var client = factory.CreateClient(new WebApplicationFactoryClientOptions
        {
            AllowAutoRedirect = false
        });

        var pending = await client.GetAsync("/");
        pending.StatusCode.Should().Be(HttpStatusCode.ServiceUnavailable);
        pending.Headers.RetryAfter.Should().NotBeNull();

        startupWork.Release();
        await startupWork.WaitForCompletionAsync();

        var ready = await client.GetAsync("/");
        ready.StatusCode.Should().Be(HttpStatusCode.OK);
    }

    [Fact]
    public async Task StartupInitializationFailure_NeverMarksReadyAndBlocksNonHealthRoutes()
    {
        var startupWork = new FailingApplicationStartupWork();
        await using var factory = CreateFactory(startupWork, Environments.Production);

        using var client = factory.CreateClient(new WebApplicationFactoryClientOptions
        {
            AllowAutoRedirect = false
        });

        await Task.Delay(TimeSpan.FromMilliseconds(250));

        var readiness = factory.Services.GetRequiredService<StartupReadinessState>();
        readiness.IsReady.Should().BeFalse();

        var root = await client.GetAsync("/");
        root.StatusCode.Should().Be(HttpStatusCode.ServiceUnavailable);
    }

    private static StartupReadinessTestFactory CreateFactory(
        IApplicationStartupWork startupWork,
        string environmentName) =>
        new(environmentName, startupWork);

    private sealed class StartupReadinessTestFactory : WebApplicationFactory<Program>
    {
        private readonly string _environmentName;
        private readonly IApplicationStartupWork _startupWork;
        private readonly string _databasePath;
        private readonly Dictionary<string, string?> _previousEnvironmentValues = new();

        public StartupReadinessTestFactory(string environmentName, IApplicationStartupWork startupWork)
        {
            _environmentName = environmentName;
            _startupWork = startupWork;
            _databasePath = Path.Combine(
                Path.GetTempPath(),
                $"hellobluegk-readiness-{Guid.NewGuid():N}.db");

            foreach (var (key, value) in CreateConfigurationValues())
            {
                var environmentKey = key.Replace(":", "__", StringComparison.Ordinal);
                _previousEnvironmentValues[environmentKey] = Environment.GetEnvironmentVariable(environmentKey);
                Environment.SetEnvironmentVariable(environmentKey, value);
            }
        }

        protected override void ConfigureWebHost(IWebHostBuilder builder)
        {
            builder.UseEnvironment(_environmentName);
            builder.ConfigureAppConfiguration((_, configurationBuilder) =>
            {
                configurationBuilder.AddInMemoryCollection(CreateConfigurationValues());
            });
            builder.ConfigureTestServices(services =>
            {
                services.RemoveAll<IApplicationStartupWork>();
                services.AddSingleton(_startupWork);
            });
        }

        private Dictionary<string, string?> CreateConfigurationValues() =>
            new()
            {
                ["ConnectionStrings:DefaultConnection"] = $"Data Source={_databasePath}",
                ["Jwt:Key"] = "01234567890123456789012345678901",
                ["Jwt:Issuer"] = "hellobluegk",
                ["Jwt:Audience"] = "hellobluegk-api",
                ["EnableRateLimiting"] = "false"
            };

        protected override void Dispose(bool disposing)
        {
            base.Dispose(disposing);

            if (!disposing)
            {
                return;
            }

            try
            {
                if (File.Exists(_databasePath))
                {
                    File.Delete(_databasePath);
                }

                foreach (var (key, value) in _previousEnvironmentValues)
                {
                    Environment.SetEnvironmentVariable(key, value);
                }
            }
            catch (IOException)
            {
                // Best-effort SQLite cleanup after the test host shuts down.
            }
        }
    }

    private sealed class BlockingApplicationStartupWork : IApplicationStartupWork
    {
        private readonly TaskCompletionSource _releaseGate = new(TaskCreationOptions.RunContinuationsAsynchronously);
        private readonly TaskCompletionSource _completionGate = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public void Release() => _releaseGate.TrySetResult();

        public Task WaitForCompletionAsync() => _completionGate.Task;

        public async Task RunAsync(WebApplication app, CancellationToken cancellationToken = default)
        {
            try
            {
                await _releaseGate.Task.WaitAsync(cancellationToken);
                await new DefaultApplicationStartupWork().RunAsync(app, cancellationToken);
            }
            finally
            {
                _completionGate.TrySetResult();
            }
        }
    }

    private sealed class FailingApplicationStartupWork : IApplicationStartupWork
    {
        public Task RunAsync(WebApplication app, CancellationToken cancellationToken = default) =>
            throw new InvalidOperationException("Simulated readiness-fatal startup failure.");
    }
}
