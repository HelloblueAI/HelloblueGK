using HB_NLP_Research_Lab.WebAPI.Data;
using HB_NLP_Research_Lab.WebAPI.Data.Models;
using Microsoft.EntityFrameworkCore;

namespace HB_NLP_Research_Lab.WebAPI.Scripts;

/// <summary>
/// Seeds the database with initial engine configurations.
/// Catalog rows keep published or commonly cited operating-point figures.
/// Efficiency stays 0 because this repository has no measured combustion
/// efficiency for these engines. 0 means unmeasured.
/// </summary>
public static class EngineSeeder
{
    internal const double UnmeasuredEfficiency = 0;
    internal const double Merlin1DSeaLevelSpecificImpulse = 282;
    internal const double Merlin1DLegacyVacuumSpecificImpulse = 311;

    private static readonly IReadOnlyDictionary<string, double> LegacySeededEfficiencies =
        new Dictionary<string, double>(StringComparer.Ordinal)
        {
            ["Raptor"] = 0.98,
            ["Merlin 1D"] = 0.99,
            ["RS-25"] = 0.99,
            ["BE-4"] = 0.97,
            ["RD-180"] = 0.98,
            ["Raptor Vacuum"] = 0.99
        };

    public static async Task SeedEnginesAsync(
        HelloblueGKDbContext context,
        ILogger logger,
        CancellationToken cancellationToken = default)
    {
        try
        {
            // Check if engines already exist
            if (await context.Engines.AnyAsync(cancellationToken))
            {
                logger.LogInformation("Engines already exist in database. Skipping seed.");
                return;
            }

            logger.LogInformation("Seeding initial engines...");

            var engines = new List<Engine>
            {
                // SpaceX Raptor Engine
                new Engine
                {
                    Name = "Raptor",
                    EngineType = "Raptor",
                    Thrust = 2200000, // Newtons (2.2 MN)
                    SpecificImpulse = 380, // seconds (vacuum)
                    ChamberPressure = 300, // bar
                    ExpansionRatio = 40,
                    Efficiency = UnmeasuredEfficiency,
                    Propellant = "LOX/Methane",
                    MixtureRatio = 3.6,
                    MassFlowRate = 650, // kg/s
                    Description = "SpaceX Raptor full-flow staged combustion rocket engine. Used on Starship and Super Heavy booster.",
                    IsActive = true,
                    CreatedAt = DateTime.UtcNow
                },

                // SpaceX Merlin 1D Engine
                new Engine
                {
                    Name = "Merlin 1D",
                    EngineType = "Merlin",
                    Thrust = 845000, // Newtons (845 kN)
                    SpecificImpulse = Merlin1DSeaLevelSpecificImpulse, // seconds (sea level)
                    ChamberPressure = 97, // bar
                    ExpansionRatio = 16,
                    Efficiency = UnmeasuredEfficiency,
                    Propellant = "RP-1/LOX",
                    MixtureRatio = 2.36,
                    MassFlowRate = 280, // kg/s
                    Description = "SpaceX Merlin 1D engine. Used on Falcon 9 and Falcon Heavy first stage.",
                    IsActive = true,
                    CreatedAt = DateTime.UtcNow
                },

                // RS-25 (Space Shuttle Main Engine)
                new Engine
                {
                    Name = "RS-25",
                    EngineType = "RS-25",
                    Thrust = 2279000, // Newtons (2.279 MN, vacuum)
                    SpecificImpulse = 452, // seconds (vacuum)
                    ChamberPressure = 204, // bar
                    ExpansionRatio = 69.5,
                    Efficiency = UnmeasuredEfficiency,
                    Propellant = "LH2/LOX",
                    MixtureRatio = 6.0,
                    MassFlowRate = 470, // kg/s
                    Description = "RS-25 (Space Shuttle Main Engine). Now used on SLS.",
                    IsActive = true,
                    CreatedAt = DateTime.UtcNow
                },

                // Blue Origin BE-4
                new Engine
                {
                    Name = "BE-4",
                    EngineType = "BE-4",
                    Thrust = 2400000, // Newtons (2.4 MN)
                    SpecificImpulse = 339, // seconds (sea level)
                    ChamberPressure = 135, // bar
                    ExpansionRatio = 20,
                    Efficiency = UnmeasuredEfficiency,
                    Propellant = "LOX/Methane",
                    MixtureRatio = 3.6,
                    MassFlowRate = 700, // kg/s
                    Description = "Blue Origin BE-4 engine. Used on New Glenn and Vulcan Centaur.",
                    IsActive = true,
                    CreatedAt = DateTime.UtcNow
                },

                // RD-180 (Russian Engine)
                new Engine
                {
                    Name = "RD-180",
                    EngineType = "RD-180",
                    Thrust = 4152000, // Newtons (4.152 MN)
                    SpecificImpulse = 338, // seconds (sea level)
                    ChamberPressure = 257, // bar
                    ExpansionRatio = 36.4,
                    Efficiency = UnmeasuredEfficiency,
                    Propellant = "RP-1/LOX",
                    MixtureRatio = 2.72,
                    MassFlowRate = 1200, // kg/s
                    Description = "RD-180 engine. Used on Atlas V.",
                    IsActive = true,
                    CreatedAt = DateTime.UtcNow
                },

                // Raptor Vacuum (for upper stage)
                new Engine
                {
                    Name = "Raptor Vacuum",
                    EngineType = "Raptor",
                    Thrust = 3500000, // Newtons (3.5 MN)
                    SpecificImpulse = 380, // seconds (vacuum optimized)
                    ChamberPressure = 300, // bar
                    ExpansionRatio = 80, // Much larger nozzle for vacuum
                    Efficiency = UnmeasuredEfficiency,
                    Propellant = "LOX/Methane",
                    MixtureRatio = 3.6,
                    MassFlowRate = 650, // kg/s
                    Description = "SpaceX Raptor Vacuum engine. Optimized for upper stage operations in vacuum.",
                    IsActive = true,
                    CreatedAt = DateTime.UtcNow
                }
            };

            await context.Engines.AddRangeAsync(engines, cancellationToken);
            await context.SaveChangesAsync(cancellationToken);

            logger.LogInformation("Successfully seeded {Count} engines", engines.Count);
        }
        catch (Exception ex)
        {
            logger.LogError(ex, "Error seeding engines: {Error}", ex.Message);
            throw;
        }
    }

    /// <summary>
    /// Clears invented catalog efficiency and the mislabeled Merlin 1D sea-level Isp
    /// on shared seed rows that still carry the original placeholder values.
    /// User-created engines are left unchanged.
    /// </summary>
    public static async Task ReconcileSeededCatalogAsync(
        HelloblueGKDbContext context,
        ILogger logger,
        CancellationToken cancellationToken = default)
    {
        var catalog = await context.Engines
            .Where(engine => engine.CreatedBy == null || engine.CreatedBy == string.Empty)
            .ToListAsync(cancellationToken);

        var updated = 0;
        foreach (var engine in catalog)
        {
            var changed = false;

            if (LegacySeededEfficiencies.TryGetValue(engine.Name, out var legacyEfficiency)
                && NearlyEqual(engine.Efficiency, legacyEfficiency))
            {
                engine.Efficiency = UnmeasuredEfficiency;
                changed = true;
            }

            if (string.Equals(engine.Name, "Merlin 1D", StringComparison.Ordinal)
                && NearlyEqual(engine.SpecificImpulse, Merlin1DLegacyVacuumSpecificImpulse))
            {
                engine.SpecificImpulse = Merlin1DSeaLevelSpecificImpulse;
                changed = true;
            }

            if (changed)
            {
                engine.UpdatedAt = DateTime.UtcNow;
                updated++;
            }
        }

        if (updated == 0)
        {
            return;
        }

        await context.SaveChangesAsync(cancellationToken);
        logger.LogInformation(
            "Reconciled {Count} seeded catalog engine(s): unmeasured efficiency stays 0, and Merlin 1D sea-level Isp is 282 s.",
            updated);
    }

    private static bool NearlyEqual(double left, double right) =>
        Math.Abs(left - right) < 0.0000001;
}
