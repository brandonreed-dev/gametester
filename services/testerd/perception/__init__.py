"""Perception tier: frames in, state out.

Nothing here depends on an engine SDK. The tier is deliberately classical first — motion blobs,
an alpha-beta tracker, perceptual fingerprints — because that path runs in single-digit
milliseconds and stays correct without a trained model. Learned detectors plug into the same
`Detector` interface later.
"""
