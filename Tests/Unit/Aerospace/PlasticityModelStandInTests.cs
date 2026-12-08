using System;
using System.Threading.Tasks;
using HB_NLP_Research_Lab.Aerospace;

namespace HelloblueGK.Tests.Unit.Aerospace;

/// <summary>
/// Creating a plasticity design used to publish mesh quality "UltraHigh",
/// 5,000,000 elements, and 10,000,000 nodes, and initialization used to mark a
/// localhost connection with a placeholder token. No mesh is generated and no
/// service is contacted. Those fields stay unset. 0 means unmeasured.
/// The HB-NLP concept label is hybrid_engine. That name is not an architecture
/// factory, so opening the concept no longer fails as an unknown engine type
/// and does not attach a different architecture.
/// </summary>
public class PlasticityModelStandInTests
{
    [Fact]
    public async Task Initialize_DoesNotClaimAConnectionOrStoreAToken()
    {
        var integration = new PlasticityEngineIntegration();

        await integration.InitializeAsync();

        integration.Connection.IsConnected.Should().BeFalse();
        integration.Connection.AuthenticationToken.Should().BeEmpty();
        integration.Connection.ApiEndpoint.Should().BeEmpty();
        integration.Connection.Version.Should().BeEmpty();
        integration.Connection.HardwareAcceleration.Should().BeFalse();
        integration.Connection.RealTimeProcessing.Should().BeFalse();
    }

    [Fact]
    public async Task HybridEngine_OpensWithoutAMeshOrAnotherArchitecture()
    {
        var integration = new PlasticityEngineIntegration();
        await integration.InitializeAsync();

        var design = await integration.CreateEngineDesignAsync(
            "hb_nlp_engine_001",
            new EngineDesignSpecs
            {
                Name = "HB-NLP-REV-001",
                EngineType = "Hybrid_Engine",
                Thrust = 3_500_000,
                ChamberDiameter = 0.65,
                ChamberPressure = 280
            });

        design.Status.Should().Be("Ready");
        design.EngineType.Should().Be("Hybrid_Engine");
        design.RevolutionaryEngine.Should().BeNull();
        design.Error.Should().BeNull();
        design.PlasticityModel.Should().NotBeNull();
        design.PlasticityModel!.ModelId.Should().NotBeNullOrWhiteSpace();
        design.PlasticityModel.MeshQuality.Should().BeEmpty();
        design.PlasticityModel.ElementCount.Should().Be(0);
        design.PlasticityModel.NodeCount.Should().Be(0);
        design.PlasticityModel.Geometry.ChamberDiameter.Should().Be(0.65);
        design.PlasticityModel.Geometry.ComplexGeometry.Should().BeFalse();
        design.PlasticityModel.Geometry.AdaptiveMesh.Should().BeFalse();
        design.PlasticityModel.Constraints.Should().BeEmpty();
        design.Specifications.Thrust.Should().Be(3_500_000);
    }

    [Fact]
    public async Task OpenInPlasticity_ReturnsTheConceptWithoutInventedMeshCounts()
    {
        var engine = new HB_NLP_RevolutionaryEngine();
        await engine.InitializeAsync();
        var declared = await engine.CreateRevolutionaryEngineAsync();

        var opened = await engine.OpenInPlasticityAsync();

        opened.Status.Should().Be("Ready");
        opened.EngineType.Should().Be("hybrid_engine");
        opened.RevolutionaryEngine.Should().BeNull();
        opened.PlasticityModel.Should().NotBeNull();
        opened.PlasticityModel!.MeshQuality.Should().BeEmpty();
        opened.PlasticityModel.ElementCount.Should().Be(0);
        opened.PlasticityModel.NodeCount.Should().Be(0);
        opened.PlasticityModel.Geometry.ChamberDiameter.Should().Be(declared.ChamberDiameter);
        opened.PlasticityModel.Geometry.ExpansionRatio.Should().Be(declared.ExpansionRatio);
        opened.PlasticityModel.Geometry.ComplexGeometry.Should().BeFalse();
        opened.PlasticityModel.Geometry.AdaptiveMesh.Should().BeFalse();
        opened.PlasticityModel.Constraints.Should().BeEmpty();
        declared.ComplexGeometry.Should().BeTrue();
        opened.Specifications.Thrust.Should().Be(declared.Thrust);
        opened.Specifications.SpecificImpulse.Should().Be(declared.SpecificImpulse);
    }

    [Fact]
    public async Task KnownArchitecture_StillAttachesAndDoesNotInventAMesh()
    {
        var integration = new PlasticityEngineIntegration();
        await integration.InitializeAsync();

        var design = await integration.CreateEngineDesignAsync(
            "vg-mesh",
            new EngineDesignSpecs
            {
                Name = "Variable",
                EngineType = "variable_geometry",
                ChamberDiameter = 0.4
            });

        design.Status.Should().Be("Ready");
        design.RevolutionaryEngine.Should().BeOfType<VariableGeometryEngine>();
        design.PlasticityModel!.MeshQuality.Should().BeEmpty();
        design.PlasticityModel.ElementCount.Should().Be(0);
        design.PlasticityModel.NodeCount.Should().Be(0);
        design.PlasticityModel.Geometry.ChamberDiameter.Should().Be(0.4);
    }

    [Fact]
    public async Task UnknownEngineType_StillFailsClosed()
    {
        var integration = new PlasticityEngineIntegration();
        await integration.InitializeAsync();

        var act = async () => await integration.CreateEngineDesignAsync(
            "unknown",
            new EngineDesignSpecs
            {
                Name = "Unknown",
                EngineType = "not_a_type"
            });

        await act.Should().ThrowAsync<ArgumentException>()
            .WithMessage("*Unknown engine type*");
    }
}
