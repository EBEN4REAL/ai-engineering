
import argparse
import json

from pathlib import Path

from src.visual_quality import (
    VisualQualityEvaluator,
)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--limit",
        type=int,
        default=15,
    )

    parser.add_argument(
        "--start",
        type=int,
        default=1,
    )

    args = parser.parse_args()

    root = Path(
        "output/productions/"
        "why-the-roman-empire-really-fell"
    )

    credits = json.loads(
        (root / "image_credits.json").read_text(
            encoding="utf-8"
        )
    )

    storyboard_path = Path(
        "output/storyboards/"
        "why-the-roman-empire-really-fell.json"
    )

    storyboard = json.loads(
        storyboard_path.read_text(
            encoding="utf-8"
        )
    )

    scenes = {
        scene["id"]: scene
        for chapter in storyboard["chapters"]
        for scene in chapter["scenes"]
    }

    evaluator = VisualQualityEvaluator()

    report = []

    selected = [
        asset
        for asset in credits
        if asset["shot_number"] >= args.start
    ][:args.limit]

    for asset in selected:

        shot_number = asset["shot_number"]

        image_path = Path(asset["local_path"])

        scene = scenes[asset["scene_id"]]

        print(
            f"\nEvaluating shot {shot_number}",
            flush=True,
        )

        try:

            assessment = evaluator.evaluate(
                image_path=image_path,
                narration=scene["narration"],
                search_query=asset["search_query"],
            )

            accepted = evaluator.is_acceptable(
                assessment
            )

            result = {
                **asset,
                "accepted": accepted,
                "assessment": assessment.model_dump(),
            }

        except Exception as error:

            result = {
                **asset,
                "accepted": False,
                "error": str(error),
            }

        report.append(result)

        status = (
            "ACCEPTED"
            if result["accepted"]
            else "REJECTED"
        )

        print(status, flush=True)

        print(
            result.get("assessment")
            or result.get("error")
        )

        report_path = (
            root / f"audit_{args.start}.json"
        )

        report_path.write_text(
            json.dumps(
                report,
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    accepted_count = sum(
        item["accepted"]
        for item in report
    )

    print("\nAUDIT COMPLETE")

    print(f"Accepted: {accepted_count}")

    print(
        f"Rejected: "
        f"{len(report) - accepted_count}"
    )

    print(f"Report: {report_path}")


if __name__ == "__main__":
    main()
