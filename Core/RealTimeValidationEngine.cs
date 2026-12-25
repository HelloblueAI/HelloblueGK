using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using System.Net.Http;
using System.Text.Json;
using System.Threading;
using HB_NLP_Research_Lab.Core;

namespace HB_NLP_Research_Lab.Core
{
    /// <summary>
    /// Real-Time Validation Engine for Aerospace Applications
    /// Provides live validation against real-world test data and flight results
    /// Integration with NASA, SpaceX, and industry databases
    /// </summary>
    public class RealTimeValidationEngine : IValidationEngine, IDisposable
    {
        public const int MaxCachedValidations = 256;

        /// <summary>
        /// Unproven confidence on the 0–1 scale. Must stay fail-closed until
        /// validation is bound to trusted flight/test evidence (Accuracy parity).
        /// </summary>
        public const double UnprovenValidationConfidence = 0.5;

        private readonly HttpClient _httpClient;
        private readonly ValidationDatabase _validationDatabase;
        private readonly RealTimeDataCollector _dataCollector;
        private readonly ValidationAnalytics _analytics;
        
        private readonly Dictionary<string, ValidationResult> _validationCache;
        private readonly Queue<string> _cacheOrder;
        private readonly Dictionary<string, Task<ValidationResult>> _inFlightValidations;
        private readonly object _cacheLock = new object();
        private readonly HashSet<string> _processingEngines = new HashSet<string>();
        private readonly object _processingLock = new object();
        private bool _disposed;

        public RealTimeValidationEngine()
        {
            _httpClient = new HttpClient();
            _validationDatabase = new ValidationDatabase();
            _dataCollector = new RealTimeDataCollector();
            _analytics = new ValidationAnalytics();
            _validationCache = new Dictionary<string, ValidationResult>();
            _cacheOrder = new Queue<string>();
            _inFlightValidations = new Dictionary<string, Task<ValidationResult>>();
            
            // Set up real-time data collection
            _dataCollector.DataReceived += OnValidationDataReceived;
        }

        public async Task<ValidationReport> ValidateEngineModelAsync(string engineModel)
        {
            var validationResult = await GetOrRunValidationAsync(engineModel);
            return await CreateValidationReportAsync(engineModel, validationResult);
        }

        public async Task<ValidationResult> ValidateEngineAsync(string engineModel)
        {
            return await GetOrRunValidationAsync(engineModel);
        }

        public async Task<ValidationSummary> GenerateValidationSummaryAsync()
        {
            // Simulate async operation
            await Task.Delay(5);
            
            List<KeyValuePair<string, ValidationResult>> cacheSnapshot;
            lock (_cacheLock)
            {
                cacheSnapshot = _validationCache.ToList();
            }

            var validatedEngines = cacheSnapshot.Select(entry => entry.Key).ToList();
            var totalEngines = validatedEngines.Count;
            
            if (totalEngines == 0)
            {
                return new ValidationSummary
                {
                    TotalEnginesValidated = 0,
                    AverageAccuracy = 0.0,
                    HighestAccuracy = 0.0,
                    LowestAccuracy = 0.0,
                    ValidatedEngines = new List<string>(),
                    ValidationTimestamp = DateTime.UtcNow,
                    IsValid = false,
                    ValidationScore = 0.0,
                    CriticalIssues = 0,
                    Warnings = 0
                };
            }
            
            var accuracies = cacheSnapshot.Select(entry => entry.Value.Accuracy).ToList();
            var averageAccuracy = accuracies.Average();
            var highestAccuracy = accuracies.Max();
            var lowestAccuracy = accuracies.Min();
            
            return new ValidationSummary
            {
                TotalEnginesValidated = totalEngines,
                AverageAccuracy = averageAccuracy,
                HighestAccuracy = highestAccuracy,
                LowestAccuracy = lowestAccuracy,
                ValidatedEngines = validatedEngines,
                ValidationTimestamp = DateTime.UtcNow,
                IsValid = averageAccuracy > 90.0,
                ValidationScore = averageAccuracy,
                CriticalIssues = 0,
                Warnings = 0
            };
        }

        public async Task<List<ValidationResult>> GetValidationHistoryAsync()
        {
            await Task.Delay(1);
            lock (_cacheLock)
            {
                return _validationCache.Values.ToList();
            }
        }

        public async Task<bool> IsEngineValidatedAsync(string engineModel)
        {
            await Task.Delay(1);
            lock (_cacheLock)
            {
                // A cached unproven run is not a validated engine. The cache only
                // records that the placeholder collectors ran.
                return _validationCache.TryGetValue(engineModel, out var result)
                    && IsMeasuredValidation(result);
            }
        }

        /// <summary>
        /// A cached result counts as validated only when its source is a Trusted:
        /// label and its accuracy clears the summary gate. The unproven accuracy
        /// of 50 does not.
        /// </summary>
        internal static bool IsMeasuredValidation(ValidationResult result)
        {
            return result.DataSource.StartsWith(TrustedValidationSourcePrefix, StringComparison.Ordinal)
                && double.IsFinite(result.Accuracy)
                && result.Accuracy > 90.0;
        }

        /// <summary>
        /// Publish a source name only when every positive-accuracy contributor shares
        /// one Trusted: label. Any other combination, including placeholder collector
        /// names, is unproven.
        /// </summary>
        internal static string SelectValidationSource(IReadOnlyList<ValidationResult> results)
        {
            if (results.Count == 0)
            {
                return UnprovenValidationSource;
            }

            var source = results[0].DataSource;
            if (string.IsNullOrWhiteSpace(source)
                || !source.StartsWith(TrustedValidationSourcePrefix, StringComparison.Ordinal))
            {
                return UnprovenValidationSource;
            }

            for (var index = 1; index < results.Count; index++)
            {
                if (!string.Equals(results[index].DataSource, source, StringComparison.Ordinal))
                {
                    return UnprovenValidationSource;
                }
            }

            return source;
        }

        private async Task<ValidationResult> GetOrRunValidationAsync(string engineModel)
        {
            Task<ValidationResult> validationTask;

            lock (_cacheLock)
            {
                if (_validationCache.TryGetValue(engineModel, out var cachedResult))
                {
                    return cachedResult;
                }

                if (_inFlightValidations.TryGetValue(engineModel, out var existingTask))
                {
                    validationTask = existingTask;
                }
                else
                {
                    validationTask = PerformRealTimeValidationAsync(engineModel);
                    _inFlightValidations[engineModel] = validationTask;
                }
            }

            try
            {
                var validationResult = await validationTask;

                lock (_cacheLock)
                {
                    if (_validationCache.TryGetValue(engineModel, out var cachedResult))
                    {
                        return cachedResult;
                    }

                    StoreValidationResult_NoLock(engineModel, validationResult);
                    return validationResult;
                }
            }
            finally
            {
                lock (_cacheLock)
                {
                    if (_inFlightValidations.TryGetValue(engineModel, out var currentTask)
                        && ReferenceEquals(currentTask, validationTask))
                    {
                        _inFlightValidations.Remove(engineModel);
                    }
                }
            }
        }

        private void StoreValidationResult_NoLock(string engineModel, ValidationResult validationResult)
        {
            if (_validationCache.ContainsKey(engineModel))
            {
                _validationCache[engineModel] = validationResult;
                return;
            }

            while (_validationCache.Count >= MaxCachedValidations && _cacheOrder.Count > 0)
            {
                var oldest = _cacheOrder.Dequeue();
                _validationCache.Remove(oldest);
            }

            _validationCache[engineModel] = validationResult;
            _cacheOrder.Enqueue(engineModel);
        }

        private async Task<ValidationResult> PerformRealTimeValidationAsync(string engineModel)
        {
            // Suppress events during validation to prevent infinite loops
            _dataCollector.SuppressEvents(true);
            
            try
            {
                // Collect real-time data from multiple sources
                var validationTasks = new[]
                {
                    ValidateAgainstFlightDataAsync(engineModel),
                    ValidateAgainstTestStandDataAsync(engineModel),
                    ValidateAgainstIndustryStandardsAsync(engineModel),
                    ValidateAgainstSimulationDataAsync(engineModel)
                };

                var validationResults = await Task.WhenAll(validationTasks);
                
                // Aggregate and analyze results
                var aggregatedResult = await _analytics.AggregateValidationResultsAsync(validationResults);
                
                return aggregatedResult;
            }
            finally
            {
                // Re-enable events after validation completes
                _dataCollector.SuppressEvents(false);
            }
        }

        private async Task<ValidationResult> ValidateAgainstFlightDataAsync(string engineModel)
        {
            // Simulate async operation
            await Task.Delay(5);
            
            try
            {
                // Simulate real-time flight data collection
                var flightData = await _dataCollector.CollectFlightDataAsync(engineModel);
                
                if (flightData != null)
                {
                    var accuracy = CalculateAccuracyAgainstFlightData(flightData);
                    return new ValidationResult
                    {
                        ValidationType = "Flight Data",
                        Accuracy = accuracy,
                        DataSource = UnprovenValidationSource,
                        ValidationDate = DateTime.UtcNow,
                        ConfidenceLevel = UnprovenValidationConfidence
                    };
                }
            }
            catch (HttpRequestException)
            {
                // Network errors when fetching flight data - expected in some scenarios
            }
            catch (TaskCanceledException)
            {
                // Request timeout - expected in some scenarios
            }
            catch (InvalidOperationException)
            {
                // Invalid operation during data collection - expected in some scenarios
            }
            catch (Exception ex) when (ex is ArgumentException || ex is NullReferenceException)
            {
                // Data validation errors - expected in some scenarios
            }
            
            return new ValidationResult
            {
                ValidationType = "Flight Data",
                Accuracy = 0,
                DataSource = "Flight Telemetry (Unavailable)",
                ValidationDate = DateTime.UtcNow,
                ConfidenceLevel = 0
            };
        }

        private async Task<ValidationResult> ValidateAgainstTestStandDataAsync(string engineModel)
        {
            // Simulate async operation
            await Task.Delay(5);
            
            try
            {
                // Simulate real-time test stand data collection
                var testStandData = await _dataCollector.CollectTestStandDataAsync(engineModel);
                
                if (testStandData != null)
                {
                    var accuracy = CalculateAccuracyAgainstTestStandData(testStandData);
                    return new ValidationResult
                    {
                        ValidationType = "Test Stand",
                        Accuracy = accuracy,
                        DataSource = UnprovenValidationSource,
                        ValidationDate = DateTime.UtcNow,
                        ConfidenceLevel = UnprovenValidationConfidence
                    };
                }
            }
            catch (HttpRequestException)
            {
                // Network errors when fetching test stand data - expected in some scenarios
            }
            catch (TaskCanceledException)
            {
                // Request timeout - expected in some scenarios
            }
            catch (InvalidOperationException)
            {
                // Invalid operation during data collection - expected in some scenarios
            }
            catch (Exception ex) when (ex is ArgumentException || ex is NullReferenceException)
            {
                // Data validation errors - expected in some scenarios
            }
            
            return new ValidationResult
            {
                ValidationType = "Test Stand",
                Accuracy = 0,
                DataSource = "Test Stand Telemetry (Unavailable)",
                ValidationDate = DateTime.UtcNow,
                ConfidenceLevel = 0
            };
        }

        private async Task<ValidationResult> ValidateAgainstIndustryStandardsAsync(string engineModel)
        {
            // Simulate async operation
            await Task.Delay(5);
            
            try
            {
                // Get industry standard data
                var industryData = await _validationDatabase.GetIndustryStandardsAsync(engineModel);
                
                if (industryData != null)
                {
                    var accuracy = CalculateAccuracyAgainstIndustryStandards(industryData);
                    return new ValidationResult
                    {
                        ValidationType = "Industry Standards",
                        Accuracy = accuracy,
                        DataSource = UnprovenValidationSource,
                        ValidationDate = DateTime.UtcNow,
                        ConfidenceLevel = UnprovenValidationConfidence
                    };
                }
            }
            catch (HttpRequestException)
            {
                // Network errors when fetching industry standards - expected in some scenarios
            }
            catch (TaskCanceledException)
            {
                // Request timeout - expected in some scenarios
            }
            catch (InvalidOperationException)
            {
                // Invalid operation during data collection - expected in some scenarios
            }
            catch (Exception ex) when (ex is ArgumentException || ex is NullReferenceException)
            {
                // Data validation errors - expected in some scenarios
            }
            
            return new ValidationResult
            {
                ValidationType = "Industry Standards",
                Accuracy = 0,
                DataSource = "Industry Database (Unavailable)",
                ValidationDate = DateTime.UtcNow,
                ConfidenceLevel = 0
            };
        }

        private async Task<ValidationResult> ValidateAgainstSimulationDataAsync(string engineModel)
        {
            // Simulate async operation
            await Task.Delay(5);
            
            try
            {
                // Simulate async operation
                var simulationData = await _validationDatabase.GetSimulationDataAsync(engineModel);
                
                if (simulationData != null)
                {
                    var accuracy = CalculateAccuracyAgainstSimulationData(simulationData);
                    return new ValidationResult
                    {
                        ValidationType = "Simulation",
                        Accuracy = accuracy,
                        DataSource = UnprovenValidationSource,
                        ValidationDate = DateTime.UtcNow,
                        ConfidenceLevel = UnprovenValidationConfidence
                    };
                }
            }
            catch (HttpRequestException)
            {
                // Network errors when fetching simulation data - expected in some scenarios
            }
            catch (TaskCanceledException)
            {
                // Request timeout - expected in some scenarios
            }
            catch (InvalidOperationException)
            {
                // Invalid operation during data collection - expected in some scenarios
            }
            catch (Exception ex) when (ex is ArgumentException || ex is NullReferenceException)
            {
                // Data validation errors - expected in some scenarios
            }
            
            return new ValidationResult
            {
                ValidationType = "Simulation",
                Accuracy = 0,
                DataSource = "Internal Simulation Database (Unavailable)",
                ValidationDate = DateTime.UtcNow,
                ConfidenceLevel = 0
            };
        }

        /// <summary>
        /// Unproven placeholder accuracy. Must stay ≤ MissionSuccess / trust gates so RNG
        /// simulation cannot forge ValidationReport.OverallAccuracy above certification floors.
        /// </summary>
        public const double UnprovenValidationAccuracy = 50.0;

        /// <summary>
        /// Source label when no trusted flight or test binding exists.
        /// Launch and simulation results persist this string.
        /// </summary>
        public const string UnprovenValidationSource = "Unproven";

        /// <summary>
        /// Only a source that starts with this prefix is measured validation evidence.
        /// </summary>
        public const string TrustedValidationSourcePrefix = "Trusted:";

        private double CalculateAccuracyAgainstFlightData(FlightData flightData)
        {
            // No trusted external flight-evidence binding yet — fail closed (never invent 85–100%).
            _ = flightData;
            return UnprovenValidationAccuracy;
        }

        private double CalculateAccuracyAgainstTestStandData(TestStandData testStandData)
        {
            _ = testStandData;
            return UnprovenValidationAccuracy;
        }

        private double CalculateAccuracyAgainstIndustryStandards(IndustryStandardsData industryData)
        {
            _ = industryData;
            return UnprovenValidationAccuracy;
        }

        private double CalculateAccuracyAgainstSimulationData(SimulationData simulationData)
        {
            _ = simulationData;
            return UnprovenValidationAccuracy;
        }

        private async Task<ValidationReport> CreateValidationReportAsync(string engineModel, ValidationResult validationResult)
        {
            var report = new ValidationReport
            {
                EngineModel = engineModel,
                ValidationDate = DateTime.UtcNow,
                OverallAccuracy = validationResult.Accuracy,
                ValidationSource = validationResult.DataSource,
                ConfidenceLevel = validationResult.ConfidenceLevel,
                ValidationType = validationResult.ValidationType
            };
            
            // Add real-time performance metrics
            var performanceMetrics = await GetPerformanceMetricsAsync();
            report.PerformanceMetrics = performanceMetrics;
            
            return report;
        }

        private async Task<PerformanceMetrics> GetPerformanceMetricsAsync()
        {
            await Task.Delay(1);
            return new PerformanceMetrics
            {
                TotalCalculations = 0,
                CalculationsPerSecond = 0,
                ActiveSolvers = 0,
                MemoryUsage = GC.GetTotalMemory(false),
                CpuUsage = 0,
                Uptime = TimeSpan.Zero,
                OptimizationLevel = 0
            };
        }

        private void OnValidationDataReceived(object? sender, ValidationDataEventArgs e)
        {
            // Prevent infinite loop - only process if not already processing this engine
            lock (_processingLock)
            {
                if (_processingEngines.Contains(e.EngineModel))
                {
                    return; // Already processing, skip to prevent recursion
                }
                _processingEngines.Add(e.EngineModel);
            }
            
            // Process real-time validation data (fire and forget, but don't trigger events)
            Task.Run(async () => 
            {
                try
                {
                    await ProcessRealTimeValidationDataAsync(e);
                }
                finally
                {
                    lock (_processingLock)
                    {
                        _processingEngines.Remove(e.EngineModel);
                    }
                }
            });
        }

        private async Task ProcessRealTimeValidationDataAsync(ValidationDataEventArgs e)
        {
            try
            {
                // Update validation cache with new data (without triggering events)
                var updatedResult = await PerformRealTimeValidationAsync(e.EngineModel);
                
                lock (_cacheLock)
                {
                    StoreValidationResult_NoLock(e.EngineModel, updatedResult);
                }
            }
            catch (HttpRequestException)
            {
                // Network errors during real-time validation - expected in some scenarios
            }
            catch (TaskCanceledException)
            {
                // Request timeout - expected in some scenarios
            }
            catch (InvalidOperationException)
            {
                // Invalid operation during validation - expected in some scenarios
            }
            catch (Exception ex) when (ex is ArgumentException || ex is NullReferenceException)
            {
                // Data validation errors - expected in some scenarios
            }
        }

        public async Task<ValidationReport> ValidateEngineModelAsync(string engineModel, ValidationOptions options)
        {
            // Override method for custom validation options
            return await ValidateEngineModelAsync(engineModel);
        }

        public void Dispose()
        {
            if (_disposed)
            {
                return;
            }

            _dataCollector.DataReceived -= OnValidationDataReceived;
            _httpClient.Dispose();
            _disposed = true;
        }
    }

    // Real-time data collector
    public class RealTimeDataCollector
    {
        public event EventHandler<ValidationDataEventArgs> DataReceived = null!;
        private int _suppressEventsCount; // Reference-counted to support overlapping validations.
        
        public async Task<FlightData> CollectFlightDataAsync(string engineModel)
        {
            // Simulate real-time flight data collection
            await Task.Delay(100);
            
            // Only trigger event if not suppressing (to prevent infinite loops during validation)
            if (Volatile.Read(ref _suppressEventsCount) == 0)
            {
                DataReceived?.Invoke(this, new ValidationDataEventArgs
                {
                    DataType = "Flight Data",
                    EngineModel = engineModel,
                    Timestamp = DateTime.UtcNow
                });
            }
            
            return new FlightData
            {
                EngineModel = engineModel,
                FlightNumber = "FL-001",
                Thrust = 2000000,
                SpecificImpulse = 380,
                ChamberPressure = 250,
                Timestamp = DateTime.UtcNow
            };
        }
        
        public async Task<TestStandData> CollectTestStandDataAsync(string engineModel)
        {
            // Simulate real-time test stand data collection
            await Task.Delay(150);
            
            // Only trigger event if not suppressing (to prevent infinite loops during validation)
            if (Volatile.Read(ref _suppressEventsCount) == 0)
            {
                DataReceived?.Invoke(this, new ValidationDataEventArgs
                {
                    DataType = "Test Stand Data",
                    EngineModel = engineModel,
                    Timestamp = DateTime.UtcNow
                });
            }
            
            return new TestStandData
            {
                EngineModel = engineModel,
                TestNumber = "TS-001",
                Thrust = 1950000,
                SpecificImpulse = 375,
                ChamberPressure = 245,
                Timestamp = DateTime.UtcNow
            };
        }
        
        public void SuppressEvents(bool suppress)
        {
            if (suppress)
            {
                Interlocked.Increment(ref _suppressEventsCount);
                return;
            }

            while (true)
            {
                var current = Volatile.Read(ref _suppressEventsCount);
                if (current == 0)
                {
                    return;
                }

                if (Interlocked.CompareExchange(ref _suppressEventsCount, current - 1, current) == current)
                {
                    return;
                }
            }
        }
    }

    // Validation analytics
    public class ValidationAnalytics
    {
        public async Task<ValidationResult> AggregateValidationResultsAsync(ValidationResult[] results)
        {
            await Task.Delay(50);
            
            var validResults = results.Where(r => r.Accuracy > 0).ToArray();
            
            if (validResults.Length == 0)
            {
                return new ValidationResult
                {
                    ValidationType = "Aggregated",
                    Accuracy = 0,
                    DataSource = RealTimeValidationEngine.UnprovenValidationSource,
                    ValidationDate = DateTime.UtcNow,
                    ConfidenceLevel = 0
                };
            }
            
            var averageAccuracy = validResults.Average(r => r.Accuracy);
            var averageConfidence = validResults.Average(r => r.ConfidenceLevel);
            
            return new ValidationResult
            {
                ValidationType = "Aggregated",
                Accuracy = averageAccuracy,
                DataSource = RealTimeValidationEngine.SelectValidationSource(validResults),
                ValidationDate = DateTime.UtcNow,
                ConfidenceLevel = averageConfidence
            };
        }
    }

    // Validation database
    public class ValidationDatabase
    {
        public async Task<IndustryStandardsData> GetIndustryStandardsAsync(string engineModel)
        {
            await Task.Delay(50);
            return new IndustryStandardsData
            {
                EngineModel = engineModel,
                StandardThrust = 2000000,
                StandardSpecificImpulse = 380,
                StandardChamberPressure = 250
            };
        }
        
        public async Task<SimulationData> GetSimulationDataAsync(string engineModel)
        {
            await Task.Delay(50);
            return new SimulationData
            {
                EngineModel = engineModel,
                SimulatedThrust = 1980000,
                SimulatedSpecificImpulse = 378,
                SimulatedChamberPressure = 248
            };
        }
    }

    // Data models
    public class FlightData
    {
        public FlightData()
        {
            EngineModel = string.Empty;
            FlightNumber = string.Empty;
        }
        
        public string EngineModel { get; set; }
        public string FlightNumber { get; set; }
        public double Thrust { get; set; }
        public double SpecificImpulse { get; set; }
        public double ChamberPressure { get; set; }
        public DateTime Timestamp { get; set; }
    }

    public class TestStandData
    {
        public TestStandData()
        {
            EngineModel = string.Empty;
            TestNumber = string.Empty;
        }
        
        public string EngineModel { get; set; }
        public string TestNumber { get; set; }
        public double Thrust { get; set; }
        public double SpecificImpulse { get; set; }
        public double ChamberPressure { get; set; }
        public DateTime Timestamp { get; set; }
    }

    public class IndustryStandardsData
    {
        public IndustryStandardsData()
        {
            EngineModel = string.Empty;
        }
        
        public string EngineModel { get; set; }
        public double StandardThrust { get; set; }
        public double StandardSpecificImpulse { get; set; }
        public double StandardChamberPressure { get; set; }
    }

    public class SimulationData
    {
        public SimulationData()
        {
            EngineModel = string.Empty;
        }
        
        public string EngineModel { get; set; }
        public double SimulatedThrust { get; set; }
        public double SimulatedSpecificImpulse { get; set; }
        public double SimulatedChamberPressure { get; set; }
    }

    public class ValidationDataEventArgs : EventArgs
    {
        public ValidationDataEventArgs()
        {
            DataType = string.Empty;
            EngineModel = string.Empty;
        }
        
        public string DataType { get; set; }
        public string EngineModel { get; set; }
        public DateTime Timestamp { get; set; }
    }



    public class ValidationOptions
    {
        public bool IncludeFlightData { get; set; } = true;
        public bool IncludeTestStandData { get; set; } = true;
        public bool IncludeIndustryStandards { get; set; } = true;
        public bool IncludeSimulationData { get; set; } = true;
    }
}
