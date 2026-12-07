namespace HB_NLP_Research_Lab
{
    /// <summary>
    /// Console formatting for <c>ComprehensiveAnalysisResult.PerformanceMetrics</c>.
    /// Overall and ConvergenceRate are ratios. Iterations is a count.
    /// ChamberPressure is bar, MaxTemperature is kelvin, and MaxStress is stored
    /// in pascals. A single percent format prints 300 bar as 30,000%, 4100 K as
    /// 410,000%, and 650 MPa as a percentage of 1. This changes the printed line
    /// only. It does not change the stored metric.
    /// </summary>
    internal static class PerformanceMetricFormat
    {
        internal static string Format(string? key, double value)
        {
            if (string.IsNullOrEmpty(key) || !double.IsFinite(value))
            {
                return value.ToString("G");
            }

            switch (key)
            {
                case "Overall":
                case "ConvergenceRate":
                    return value.ToString("P");
                case "Iterations":
                    return value.ToString("N0");
                case "ChamberPressure":
                    return $"{value:0.###} bar";
                case "MaxTemperature":
                    return $"{value:N0} K";
                case "MaxStress":
                    return $"{value / 1e6:F1} MPa";
                default:
                    // MeshQuality is copied from the request and is not a normalized ratio.
                    return value.ToString("G");
            }
        }
    }
}
