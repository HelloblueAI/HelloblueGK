using System.Linq;
using System.Threading.Tasks;
using HB_NLP_Research_Lab.Aerospace;
using HB_NLP_Research_Lab.Models;

namespace HelloblueGK.Tests.Unit.Aerospace;

/// <summary>
/// Creating a plasticity model used to publish alloy properties and a wall
/// temperature that were never measured, and an empty optimization used to
/// substitute a second nozzle. It also marked every model as complex geometry
/// with an adaptive mesh, and it attached a fixed mount and a centerline
/// symmetry plane that the request never declared. Declared geometry, chamber
/// pressure, and thrust still copy through. 0 means unmeasured. False means
/// the mesh flag or boundary condition was not declared.
/// </summary>
public class PlasticityMaterialGeometryStandInTests
{
    [Fact]
    public async Task CreatedDesign_KeepsDeclaredGeometryAndDoesNotInventMaterialProperties()
    {
        var integration = new PlasticityEngineIntegration();
        await integration.InitializeAsync();

        var design = await integration.CreateEngineDesignAsync("material-stand-in", Specs());

        var geometry = design.PlasticityModel!.Geometry;
        geometry.ChamberDiameter.Should().Be(0.65);
        geometry.ChamberLength.Should().Be(1.4);
        geometry.ThroatDiameter.Should().Be(0.293);
        geometry.ExitDiameter.Should().Be(1.564192);
        geometry.ExpansionRatio.Should().Be(28.5);
        geometry.NozzleLength.Should().Be(2.8);
        geometry.ComplexGeometry.Should().BeFalse();
        geometry.AdaptiveMesh.Should().BeFalse();
        design.PlasticityModel.Constraints.Should().BeEmpty();

        var materials = design.PlasticityModel.Materials;
        materials.Select(material => material.Name).Should().Equal("Chamber Material", "Nozzle Material");
        materials.Select(material => material.Type).Should().Equal(
            "High-Temperature Alloy",
            "Carbon-Carbon Composite");
        materials.Should().OnlyContain(material =>
            material.Density == 0
            && material.ThermalConductivity == 0
            && material.YieldStrength == 0
            && material.TemperatureLimit == 0);

        design.PlasticityModel.Loads.Should().ContainSingle(load => load.Type == "Pressure")
            .Which.Magnitude.Should().Be(280 * 100_000);
        design.PlasticityModel.Loads.Should().ContainSingle(load => load.Type == "Structural")
            .Which.Magnitude.Should().Be(3_500_000);
        design.PlasticityModel.Loads.Should().ContainSingle(load => load.Type == "Thermal")
            .Which.Magnitude.Should().Be(0);
        design.PlasticityModel.OptimizedGeometry.Should().BeNull();
    }

    [Fact]
    public async Task Optimization_DoesNotSubstituteGeometryWhenNoOptimumWasComputed()
    {
        var integration = new PlasticityEngineIntegration();
        await integration.InitializeAsync();
        var design = await integration.CreateEngineDesignAsync("geometry-stand-in", Specs());

        var optimization = await integration.OptimizeEngineDesignAsync(
            design.DesignId,
            new OptimizationParameters());

        optimization.OptimizedParameters.Should().BeEmpty();
        var optimized = design.PlasticityModel!.OptimizedGeometry;
        optimized.Should().NotBeNull();
        optimized!.ChamberDiameter.Should().Be(0);
        optimized.ChamberLength.Should().Be(0);
        optimized.ThroatDiameter.Should().Be(0);
        optimized.ExitDiameter.Should().Be(0);
        optimized.ExpansionRatio.Should().Be(0);
        optimized.NozzleLength.Should().Be(0);
        optimized.ComplexGeometry.Should().BeFalse();
        optimized.AdaptiveMesh.Should().BeFalse();

        design.PlasticityModel.Geometry.ChamberDiameter.Should().Be(0.65);
        design.PlasticityModel.Geometry.ExpansionRatio.Should().Be(28.5);
        design.PlasticityModel.Geometry.NozzleLength.Should().Be(2.8);
    }

    private static EngineDesignSpecs Specs()
    {
        return new EngineDesignSpecs
        {
            Name = "HB-NLP stand-in",
            EngineType = "variable_geometry",
            Thrust = 3_500_000,
            ChamberPressure = 280,
            ChamberDiameter = 0.65,
            ChamberLength = 1.4,
            ThroatDiameter = 0.293,
            ExitDiameter = 1.564192,
            ExpansionRatio = 28.5,
            NozzleLength = 2.8
        };
    }
}
