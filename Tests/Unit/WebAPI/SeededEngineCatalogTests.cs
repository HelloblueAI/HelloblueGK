using HB_NLP_Research_Lab.WebAPI.Data;
using HB_NLP_Research_Lab.WebAPI.Data.Models;
using HB_NLP_Research_Lab.WebAPI.Scripts;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Logging.Abstractions;

namespace HelloblueGK.Tests.Unit.WebAPI;

/// <summary>
/// Seeded catalog engines used to publish invented combustion efficiency
/// (0.97–0.99) and a Merlin 1D sea-level Isp of 311 s. Launch mission success
/// reads Engine.Efficiency, and GET /engines returns the catalog row. Efficiency
/// now stays 0 until measured. Merlin 1D sea-level Isp is the published 282 s.
/// </summary>
public class SeededEngineCatalogTests
{
    [Fact]
    public async Task SeedEnginesAsync_LeavesEfficiencyUnmeasured_AndUsesMerlinSeaLevelIsp()
    {
        await using var context = CreateContext();

        await EngineSeeder.SeedEnginesAsync(context, NullLogger.Instance);

        var engines = await context.Engines.AsNoTracking().OrderBy(engine => engine.Name).ToListAsync();
        engines.Should().HaveCount(6);
        engines.Should().OnlyContain(engine => engine.Efficiency == 0);
        engines.Should().OnlyContain(engine => string.IsNullOrWhiteSpace(engine.CreatedBy));

        var merlin = engines.Single(engine => engine.Name == "Merlin 1D");
        merlin.SpecificImpulse.Should().Be(282);
        merlin.Description.Should().NotContain("Most reliable");

        engines.Single(engine => engine.Name == "RS-25").Description.Should().NotContain("Most efficient");
        engines.Single(engine => engine.Name == "RD-180").Description.Should().NotContain("Extremely powerful");
    }

    [Fact]
    public async Task ReconcileSeededCatalogAsync_ClearsLegacyPlaceholders_AndLeavesOwnedEnginesAlone()
    {
        await using var context = CreateContext();
        context.Engines.AddRange(
            new Engine
            {
                Name = "Merlin 1D",
                EngineType = "Merlin",
                SpecificImpulse = 311,
                Efficiency = 0.99,
                CreatedBy = null
            },
            new Engine
            {
                Name = "Raptor",
                EngineType = "Raptor",
                SpecificImpulse = 380,
                Efficiency = 0.98,
                CreatedBy = null
            },
            new Engine
            {
                Name = "alice-merlin",
                EngineType = "Merlin",
                SpecificImpulse = 311,
                Efficiency = 0.99,
                CreatedBy = "alice"
            },
            new Engine
            {
                Name = "Merlin 1D custom",
                EngineType = "Merlin",
                SpecificImpulse = 300,
                Efficiency = 0.91,
                CreatedBy = null
            });
        await context.SaveChangesAsync();

        await EngineSeeder.ReconcileSeededCatalogAsync(context, NullLogger.Instance);

        var engines = await context.Engines.AsNoTracking().ToListAsync();
        var catalogMerlin = engines.Single(engine => engine.Name == "Merlin 1D");
        catalogMerlin.Efficiency.Should().Be(0);
        catalogMerlin.SpecificImpulse.Should().Be(282);

        engines.Single(engine => engine.Name == "Raptor").Efficiency.Should().Be(0);

        var owned = engines.Single(engine => engine.Name == "alice-merlin");
        owned.Efficiency.Should().Be(0.99);
        owned.SpecificImpulse.Should().Be(311);

        var customCatalog = engines.Single(engine => engine.Name == "Merlin 1D custom");
        customCatalog.Efficiency.Should().Be(0.91);
        customCatalog.SpecificImpulse.Should().Be(300);
    }

    private static HelloblueGKDbContext CreateContext()
    {
        var options = new DbContextOptionsBuilder<HelloblueGKDbContext>()
            .UseSqlite($"Data Source=file:seed-catalog-{Guid.NewGuid():N}?mode=memory&cache=shared")
            .Options;

        var context = new HelloblueGKDbContext(options);
        context.Database.OpenConnection();
        context.Database.EnsureCreated();
        return context;
    }
}
