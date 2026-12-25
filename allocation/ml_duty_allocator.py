import random


class DutyAllocator:
    """
    Smart Exam Duty Allocation Engine.

    Hard constraints:
    - Faculty must be available.
    - Faculty cannot get two duties in same exam session.
    - Same faculty cannot be Supervisor and Reliever in same session.
    - Department diversity is preferred inside a room.
    """

    def __init__(self, faculty, rooms, sessions, availability=None):
        self.faculty = faculty or []
        self.rooms = rooms or []
        self.sessions = sessions or []
        self.availability = availability or []

    def faculty_department(self, member):
        return (
            member.get("department_name")
            or member.get("department")
            or "Other"
        )

    def faculty_id(self, member):
        return (
            member.get("id")
            or member.get("faculty_id")
            or member.get("employee_id")
        )

    def faculty_name(self, member):
        return (
            member.get("name")
            or member.get("faculty_name")
            or member.get("full_name")
            or "Unknown Faculty"
        )

    def is_available(self, faculty_member, session):
        faculty_id = self.faculty_id(faculty_member)

        session_id = (
            session.get("id")
            or session.get("session_id")
        )

        # If availability data is not available,
        # consider faculty available.
        if not self.availability:
            return True

        for item in self.availability:
            item_faculty = (
                item.get("faculty_id")
                or item.get("employee_id")
            )

            item_session = (
                item.get("session_id")
                or item.get("exam_session_id")
            )

            if str(item_faculty) == str(faculty_id):
                if item_session is None:
                    return item.get("available", True)

                if str(item_session) == str(session_id):
                    return item.get("available", True)

        return True

    def room_capacity(self, room):
        return int(
            room.get("capacity")
            or room.get("seating_capacity")
            or 30
        )

    def supervisors_required(self, room):
        capacity = self.room_capacity(room)

        # Basic rule.
        # Change later according to college/MSBTE requirement.
        if capacity <= 30:
            return 1
        if capacity <= 60:
            return 2
        if capacity <= 90:
            return 3

        return max(1, (capacity + 29) // 30)

    def score(self, faculty_member, used_departments, duty_count):
        department = self.faculty_department(faculty_member)

        score = 0

        # Prefer department diversity.
        if department not in used_departments:
            score += 50

        # Prefer faculty with fewer duties.
        score += max(0, 30 - duty_count * 5)

        # Small random component to avoid identical allocation.
        score += random.randint(0, 10)

        return score

    def generate(self):
        result = []
        duty_counter = {}

        for member in self.faculty:
            duty_counter[str(self.faculty_id(member))] = 0

        for session in self.sessions:

            session_id = (
                session.get("id")
                or session.get("session_id")
            )

            session_name = (
                session.get("name")
                or session.get("exam_name")
                or f"Session {session_id}"
            )

            session_rooms = session.get("rooms")

            if session_rooms:
                rooms = session_rooms
            else:
                rooms = self.rooms

            used_faculty = set()

            session_result = {
                "session_id": session_id,
                "session_name": session_name,
                "supervisors": [],
                "relievers": [],
            }

            for room in rooms:

                room_id = (
                    room.get("id")
                    or room.get("room_id")
                )

                room_name = (
                    room.get("name")
                    or room.get("room_number")
                    or f"Room {room_id}"
                )

                required = self.supervisors_required(room)

                candidates = []

                for member in self.faculty:

                    faculty_id = self.faculty_id(member)

                    if faculty_id is None:
                        continue

                    faculty_key = str(faculty_id)

                    if faculty_key in used_faculty:
                        continue

                    if not self.is_available(member, session):
                        continue

                    candidates.append(member)

                if not candidates:
                    continue

                used_departments = set()

                scored = []

                for member in candidates:

                    faculty_key = str(
                        self.faculty_id(member)
                    )

                    score = self.score(
                        member,
                        used_departments,
                        duty_counter.get(
                            faculty_key,
                            0
                        ),
                    )

                    scored.append(
                        (score, member)
                    )

                scored.sort(
                    key=lambda item: item[0],
                    reverse=True,
                )

                selected = scored[:required]

                room_supervisors = []

                for _, member in selected:

                    faculty_id = self.faculty_id(member)
                    faculty_key = str(faculty_id)

                    used_faculty.add(faculty_key)

                    department = self.faculty_department(
                        member
                    )

                    used_departments.add(department)

                    duty_counter[faculty_key] = (
                        duty_counter.get(
                            faculty_key,
                            0
                        ) + 1
                    )

                    room_supervisors.append(
                        {
                            "faculty_id": faculty_id,
                            "employee_id": member.get(
                                "employee_id",
                                faculty_id,
                            ),
                            "faculty_name": self.faculty_name(
                                member
                            ),
                            "department": department,
                            "room_id": room_id,
                            "room_name": room_name,
                            "role": "Supervisor",
                        }
                    )

                session_result["supervisors"].extend(
                    room_supervisors
                )

            # Reliever selection
            reliever_candidates = []

            for member in self.faculty:

                faculty_id = self.faculty_id(member)

                if faculty_id is None:
                    continue

                faculty_key = str(faculty_id)

                if faculty_key in used_faculty:
                    continue

                if not self.is_available(member, session):
                    continue

                reliever_candidates.append(member)

            reliever_candidates.sort(
                key=lambda member: duty_counter.get(
                    str(self.faculty_id(member)),
                    0,
                )
            )

            # Select 1 reliever by default.
            for member in reliever_candidates[:1]:

                faculty_id = self.faculty_id(member)
                faculty_key = str(faculty_id)

                duty_counter[faculty_key] = (
                    duty_counter.get(
                        faculty_key,
                        0
                    ) + 1
                )

                session_result["relievers"].append(
                    {
                        "faculty_id": faculty_id,
                        "employee_id": member.get(
                            "employee_id",
                            faculty_id,
                        ),
                        "faculty_name": self.faculty_name(
                            member
                        ),
                        "department": self.faculty_department(
                            member
                        ),
                        "role": "Reliever",
                    }
                )

            result.append(session_result)

        return {
            "status": "success",
            "message": "Duty generated successfully.",
            "sessions": result,
        }