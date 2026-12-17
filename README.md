This repository contains guidelines, templates and tools to run the mentoring program at the deRSE conference.

## Running the mentoring program

For sending out notification emails to all mentors and mentees, do the following:

* Prepare a CSV file with the columns from [the example file](./sending/example.csv). Each row is a mentor-mentee pair.
* The non-self-explanatory columns are:
    * `self_requested`: "yes" if the submitter indicated that they want mentoring and "no" if the mentoring was requested by the program committee
    * `mentor_unsure`: Some mentors only indicated that they might be willing to mentor. These are marked with "yes"
* Look through the templates in `./templates` and update them to your liking
* Prepare a PDF of the mentoring guidelines
* Prepare a Python environment with `requirements.txt` installed run
* Run the Python script in dry-run:
    * `python sending/send.py --dry-run --from-email <your/email> --guidelines <path/to/guidelines> <your/csvfile>`
    * Check that the emails look like you expect them to.
* Double check the additional options for mail server options etc. in `python sending/send.py --help`
* Run without `--dry-run` to send out the actual data
