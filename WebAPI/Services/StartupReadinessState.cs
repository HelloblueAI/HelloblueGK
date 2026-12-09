namespace HB_NLP_Research_Lab.WebAPI.Services;

/// <summary>
/// Tracks whether post-start initialization (database and reconciliation) has completed.
/// </summary>
public sealed class StartupReadinessState
{
    private volatile bool _isReady;

    public bool IsReady => _isReady;

    public void MarkReady() => _isReady = true;
}
