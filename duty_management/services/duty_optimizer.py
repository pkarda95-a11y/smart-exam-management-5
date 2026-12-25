
from django.db.models import Count, Q

from duty_management.models import DutyAssignment
from duty_management.ml.faculty_duty_ml import FacultyDutyML


class DutyOptimizer:
    """
    ML-based faculty duty optimizer.

    Hard constraints are handled by DutyRuleEngine.
    ML ranks eligible faculty, and the optimizer assigns
    supervisors and relievers without reusing faculty.
    """

    def __init__(self, timetable_entry, rooms, rule_engine):
        self.timetable_entry = timetable_entry
        self.rooms = list({
            room.pk: room for room in rooms
        }.values())
        self.rule_engine = rule_engine

    # =====================================================
    # ML RANKING
    # =====================================================

    def rank_faculty(self, faculty_list, duty_type):
        """
        Balance each duty type across faculty, then use ML suitability
        to choose among faculty with the same role-specific workload.
        """

        faculty_list = list(faculty_list)
        ranked = []
        seen_ids = set()

        for faculty in faculty_list:
            if faculty.pk in seen_ids:
                continue

            seen_ids.add(faculty.pk)

        duty_counts = {
            item["faculty_id"]: item
            for item in (
                DutyAssignment.objects
                .filter(faculty_id__in=seen_ids)
                .exclude(status__in=("CANCELLED", "REPLACED"))
                .values("faculty_id")
                .annotate(
                    supervisor_duties=Count(
                        "id",
                        filter=Q(duty_type="SUPERVISOR"),
                    ),
                    reliever_duties=Count(
                        "id",
                        filter=Q(duty_type="RELIEVER"),
                    ),
                )
            )
        }

        ranked_faculty_ids = set()
        for faculty in faculty_list:
            if (
                faculty.pk not in seen_ids
                or faculty.pk in ranked_faculty_ids
            ):
                continue
            ranked_faculty_ids.add(faculty.pk)

            model = FacultyDutyML(
                faculty=faculty,
                timetable_entry=self.timetable_entry,
            )

            prediction = model.predict()

            if not isinstance(prediction, dict):
                raise ValueError(
                    "Faculty ML model returned an invalid prediction."
                )

            if "score" not in prediction:
                raise ValueError(
                    "Faculty ML prediction is missing its score."
                )

            counts = duty_counts.get(faculty.pk, {})
            role_duty_count = counts.get(
                "supervisor_duties"
                if duty_type == "SUPERVISOR"
                else "reliever_duties",
                0,
            )
            ranked.append({
                "faculty": faculty,
                "score": prediction["score"],
                "features": prediction.get("features", {}),
                "role_duty_count": role_duty_count,
            })

        ranked.sort(
            key=lambda item: (
                item["role_duty_count"],
                -float(item["score"]),
                item["faculty"].pk,
            )
        )

        return ranked

    # =====================================================
    # SUPERVISOR ALLOCATION
    # =====================================================

    def allocate_supervisors(self):
        """
        Allocate exactly one supervisor per unique room.

        Faculty cannot be reused for another room in this
        examination. Hard rules are checked for each room.
        """

        allocations = []
        used_faculty_ids = set()

        if not self.rooms:
            raise ValueError(
                "No rooms are available for duty allocation."
            )

        for room in self.rooms:
            candidates = (
                self.rule_engine
                .get_valid_faculty_for_room(room)
            )

            candidates = [
                faculty
                for faculty in candidates
                if faculty.pk not in used_faculty_ids
            ]

            ranked = self.rank_faculty(
                candidates,
                duty_type="SUPERVISOR",
            )

            if not ranked:
                raise ValueError(
                    f"No eligible faculty available for room "
                    f"{room.room_number}."
                )

            selected = ranked[0]
            faculty = selected["faculty"]

            allocations.append({
                "faculty": faculty,
                "room": room,
                "duty_type": "SUPERVISOR",
                "score": selected["score"],
                "features": selected["features"],
            })

            used_faculty_ids.add(faculty.pk)

        return allocations

    # =====================================================
    # RELIEVER COUNT
    # =====================================================

    @staticmethod
    def get_reliever_count(supervisor_count):
        """
        One reliever per group of up to five supervisors, rounding up.

        1-5 supervisors   -> 1 reliever
        6-10 supervisors  -> 2 relievers
        11-15 supervisors -> 3 relievers
        """

        if supervisor_count <= 0:
            return 0

        return (supervisor_count + 4) // 5

    # =====================================================
    # RELIEVER ALLOCATION
    # =====================================================

    def allocate_relievers(
        self,
        supervisor_allocations,
        required_relievers=None,
    ):
        """
        Allocate relievers using ML ranking.

        A reliever cannot also be a supervisor for the
        same examination.
        """

        if self.timetable_entry.exam_mode == "ONLINE":
            if self.timetable_entry.reliever_required is None:
                raise ValueError(
                    "The Exam Coordinator must choose whether an online "
                    "exam needs a reliever before generating duties."
                )
            if not self.timetable_entry.reliever_required:
                return []

        supervisor_count = len(supervisor_allocations)
        if (
            self.timetable_entry.exam_mode == "ONLINE"
            and self.timetable_entry.reliever_required is False
        ):
            return []

        if required_relievers is None:
            required_relievers = self.get_reliever_count(
                supervisor_count
            )

        if required_relievers == 0:
            return []

        used_faculty_ids = {
            item["faculty"].pk
            for item in supervisor_allocations
        }

        candidates = (
            self.rule_engine.get_valid_session_faculty()
        )

        candidates = [
            faculty
            for faculty in candidates
            if faculty.pk not in used_faculty_ids
        ]

        ranked = self.rank_faculty(
            candidates,
            duty_type="RELIEVER",
        )

        if len(ranked) < required_relievers:
            raise ValueError(
                f"Need {required_relievers} relievers, "
                f"but only {len(ranked)} eligible faculty "
                f"are available."
            )

        relievers = []

        for item in ranked[:required_relievers]:
            relievers.append({
                "faculty": item["faculty"],
                "room": None,
                "duty_type": "RELIEVER",
                "score": item["score"],
                "features": item["features"],
            })

        return relievers

    # =====================================================
    # COMPLETE OPTIMIZATION
    # =====================================================

    def optimize(self, required_relievers=None):
        """
        Run the complete allocation pipeline.
        """

        supervisors = self.allocate_supervisors()

        relievers = self.allocate_relievers(
            supervisors,
            required_relievers=required_relievers,
        )

        return {
            "supervisors": supervisors,
            "relievers": relievers,
        }
