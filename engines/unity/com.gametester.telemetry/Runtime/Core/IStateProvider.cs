namespace GameTester.Telemetry
{
    /// <summary>
    /// Implemented by the game to describe its state. Called every state tick; the snapshot and its
    /// collections are reused, so implementations should fill and add, never allocate per call.
    /// </summary>
    public interface IStateProvider
    {
        /// <summary>Declare what this game can actually report. Called once, before the first state.</summary>
        void FillCapabilities(Capabilities capabilities);

        /// <summary>Fill the snapshot. Collections are already cleared.</summary>
        void FillState(StateSnapshot snapshot);
    }
}
