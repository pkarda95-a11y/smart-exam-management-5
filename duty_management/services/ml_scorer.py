from duty_management.ml.faculty_duty_ml import FacultyDutyML


class FacultyMLScorer:

    def __init__(self, faculty, timetable_entry):
        self.faculty = faculty
        self.timetable_entry = timetable_entry

    def predict(self):

        model = FacultyDutyML(
            faculty=self.faculty,
            timetable_entry=self.timetable_entry,
        )

        return model.predict()

    def score(self):

        result = self.predict()

        return result["score"]