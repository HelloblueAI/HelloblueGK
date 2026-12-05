using System.Threading.Tasks;
using HB_NLP_Research_Lab.Aerospace;
using HB_NLP_Research_Lab.Models;
using HB_NLP_Research_Lab.Physics;

namespace HelloblueGK.Tests.Unit.Aerospace;

/// <summary>
/// A new CFD result used to claim 1.5 TFLOPS, 1008 GB/s, 1 ms latency, 1000
/// simulations per second, and 95% efficiency. The real-time simulation path
/// also published 60 FPS, 16 ms, 99% accuracy, 85% utilization, a 60 s run, and
/// a 2.5 MN flow card. Nothing was measured. 0 means unmeasured. A requested
/// duration is not a simulation time.
/// </summary>
public class PlasticitySimulationStandInTests
{
    [Fact]
    public void NewCfdResult_DoesNotPublishHardwarePerformance()
    {
        var metrics = new CfdAnalysisResult().PerformanceMetrics;

        metrics.ComputationSpeed.Should().Be(0);
        metrics.MemoryBandwidth.Should().Be(0);
        metrics.Latency.Should().Be(0);
        metrics.Throughput.Should().Be(0);
        metrics.Efficiency.Should().Be(0);
        metrics.Accuracy.Should().Be(0);
        metrics.HardwareUtilization.Should().Be(0);
    }

    [Fact]
    public async Task ArchitecturePhysicsAnalysis_DoesNotPublishHardwarePerformance()
    {
        var created = await new RevolutionaryEngineArchitectures()
            .CreateVariableGeometryEngineAsync("cfd-metrics", new VariableGeometrySpecs());

        AssertUnmeasured(created.PhysicsAnalysis.PerformanceMetrics);
        AssertUnmeasured(created.MultiPhysicsAnalysis.FluidAnalysis.PerformanceMetrics);
    }

    [Fact]
    public async Task HardwareCfd_DoesNotPublishHardwarePerformance()
    {
        var engine = new PlasticityHardwareEngine();
        await engine.InitializeAsync();

        var result = await engine.PerformCfdAnalysisAsync(
            new HB_NLP_Research_Lab.Models.EngineModel { Name = "unmeasured" },
            new CfdParameters());

        AssertUnmeasured(result.PerformanceMetrics);
        result.PressureDistribution.Should().BeEmpty();
    }

    [Fact]
    public async Task RealTimeSimulation_DoesNotPublishFlowFrameRateOrAccuracy()
    {
        var integration = new PlasticityEngineIntegration();
        await integration.InitializeAsync();
        await integration.CreateEngineDesignAsync(
            "sim-stand-in",
            new EngineDesignSpecs
            {
                Name = "Stand-in",
                EngineType = "variable_geometry",
                Thrust = 1,
                SpecificImpulse = 1,
                ChamberPressure = 1,
                ExpansionRatio = 2
            });

        var result = await integration.RunRealTimeSimulationAsync(
            "sim-stand-in",
            new SimulationParameters { Duration = 120, TimeStep = 0.0005 });

        result.DesignId.Should().Be("sim-stand-in");
        result.SimulationTime.Should().Be(0);
        result.RealTimeData.Should().BeEmpty();
        result.VisualizationData.Should().BeEmpty();
        result.PerformanceMetrics.FrameRate.Should().Be(0);
        result.PerformanceMetrics.Latency.Should().Be(0);
        result.PerformanceMetrics.Accuracy.Should().Be(0);
        result.PerformanceMetrics.HardwareUtilization.Should().Be(0);
    }

    private static void AssertUnmeasured(CfdPerformanceMetrics metrics)
    {
        metrics.ComputationSpeed.Should().Be(0);
        metrics.MemoryBandwidth.Should().Be(0);
        metrics.Latency.Should().Be(0);
        metrics.Throughput.Should().Be(0);
        metrics.Efficiency.Should().Be(0);
    }
}
