add_numbers<-function(a,b){
  result<-a+b
  return(result)
}
sum_results<-add_numbers(5,3)
print(sum_results)


calculate_average<-function(scores){
  average<-mean(scores)
  return(average)
}

class_a<-c(70,80,65,90,95)
class_b<-c(60,75,88,92,70)

average_a<-calculate_average(class_a)
average_b<-calculate_average(class_b)

cat("Class A average:",average_a,"\n")
cat("Class B average:",average_b,"\n")

ls()