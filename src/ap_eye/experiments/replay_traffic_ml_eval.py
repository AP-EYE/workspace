"""Rebuild the frozen ML result from public vectors; no network, activation or retuning."""
import argparse
import json
from pathlib import Path

from ap_eye.analyzers.ml_window_adapter import WINDOW_FEATURES
from ap_eye.analyzers.train_ml_screening import train_bundle
from .traffic_ml_eval import API, calibrate_threshold, metrics


def replay(directory, model_output):
    root = Path(directory)
    rows = json.loads((root / 'windows.json').read_text())
    expected = json.loads((root / 'report.json').read_text())
    train = [row['vector'] for row in rows if row['split'] == 'train']
    validation = [row['vector'] for row in rows if row['split'] == 'validation']
    bundle = train_bundle(detector_name='iforest', features=list(WINDOW_FEATURES), api_id=API,
                          baseline_windows=train,
                          params={'n_estimators': 64, 'contamination': .1, 'random_state': 255, 'n_jobs': 1},
                          output_path=model_output)
    threshold = calibrate_threshold(bundle.model.decision_function(validation).tolist())
    assert abs(threshold - expected['training']['threshold']) < 1e-12
    test = [row for row in rows if row['split'] == 'test']
    saved = {row['case_id']: row for row in json.loads((root / 'evaluation-windows.json').read_text())}
    for row in test:
        if row['vector'] is None:
            row['prediction'] = None
        else:
            score = float(bundle.model.decision_function([row['vector']])[0])
            assert abs(score - saved[row['case_id']]['ml_result']['score']) < 1e-12
            row['prediction'] = bool(score > threshold)
    actual = metrics(test, 'prediction')
    assert actual == expected['window_ml']
    return {'threshold_and_all_scored_test_values_match': True,
            'metrics_match': True, 'window_ml': actual,
            'no_network_or_model_activation': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('directory')
    parser.add_argument('--model-output', required=True)
    args = parser.parse_args()
    print(json.dumps(replay(args.directory, args.model_output), indent=2))
